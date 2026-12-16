// From https://github.com/n-IA-hane/esphome-lvgl-gif
// If my work has helped you, please consider a donation.
// Your support helps me maintain this project and build new ones.
// https://github.com/sponsors/n-IA-hane

#include "gif_decoder.h"

#include <cstring>

namespace esphome::lvgl_gif {

namespace {

constexpr size_t HEADER_SIZE = 14;
constexpr size_t TABLE_ENTRY_SIZE = 6;
constexpr size_t FRAME_HEADER_SIZE = 16;
constexpr uint8_t FLAG_TRANSPARENT = 0x02;
constexpr uint16_t MAX_CODES = 4096;

inline uint16_t read16(const uint8_t *p) { return static_cast<uint16_t>(p[0] | (p[1] << 8)); }
inline uint32_t read32(const uint8_t *p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}

}  // namespace

bool GifDecoder::open(const uint8_t *data, size_t size) {
  this->data_ = nullptr;
  if (data == nullptr || size < HEADER_SIZE || std::memcmp(data, "LGIF", 4) != 0 || data[4] != 1)
    return false;
  uint16_t width = read16(data + 6);
  uint16_t height = read16(data + 8);
  uint16_t total = read16(data + 10);
  uint16_t forward = read16(data + 12);
  if (width == 0 || height == 0 || forward == 0 || forward > total || HEADER_SIZE + TABLE_ENTRY_SIZE * total > size)
    return false;
  this->data_ = data;
  this->size_ = size;
  this->width_ = width;
  this->height_ = height;
  this->total_frames_ = total;
  this->forward_frames_ = forward;
  return true;
}

uint16_t GifDecoder::delay_ms(uint16_t entry) const {
  if (!this->is_open() || entry >= this->total_frames_)
    return 0;
  return read16(this->data_ + HEADER_SIZE + TABLE_ENTRY_SIZE * entry + 4);
}

bool GifDecoder::paint(uint16_t entry, uint8_t *canvas, size_t stride, uint8_t *scratch) const {
  if (!this->is_open() || entry >= this->total_frames_)
    return false;
  uint32_t offset = read32(this->data_ + HEADER_SIZE + TABLE_ENTRY_SIZE * entry);
  if (offset > this->size_ || this->size_ - offset < FRAME_HEADER_SIZE)
    return false;
  const uint8_t *p = this->data_ + offset;
  const uint16_t left = read16(p), top = read16(p + 2), w = read16(p + 4), h = read16(p + 6);
  const bool has_transparent = (p[8] & FLAG_TRANSPARENT) != 0;
  const uint8_t transparent = p[9];
  const uint16_t colors = static_cast<uint16_t>(p[10]) + 1;
  const uint8_t min_code = p[11];
  const uint32_t data_len = read32(p + 12);
  if (w == 0 || h == 0)
    return true;  // nothing changed in this frame
  if (left + w > this->width_ || top + h > this->height_ || min_code < 2 || min_code > 8)
    return false;
  const size_t remaining = this->size_ - offset - FRAME_HEADER_SIZE;
  if (remaining < colors * 2u || remaining - colors * 2u < data_len)
    return false;

  // The palette sits unaligned in flash; copy it once so the pixel loop is cheap.
  uint16_t palette[256];
  std::memcpy(palette, p + FRAME_HEADER_SIZE, colors * 2u);
  const uint8_t *in = p + FRAME_HEADER_SIZE + colors * 2u;
  const uint8_t *const in_end = in + data_len;

  auto *prefix = reinterpret_cast<uint16_t *>(scratch);
  uint8_t *suffix = scratch + MAX_CODES * 2;
  uint8_t *stack = suffix + MAX_CODES;

  const uint16_t clear = static_cast<uint16_t>(1u << min_code);
  const uint16_t end = clear + 1;
  uint16_t avail = clear + 2;
  uint8_t code_size = min_code + 1;
  uint16_t mask = static_cast<uint16_t>((1u << code_size) - 1);
  int32_t old = -1;
  uint8_t first = 0;
  uint32_t bits = 0;
  uint8_t bit_count = 0;

  auto *row = reinterpret_cast<uint16_t *>(canvas + stride * top) + left;
  uint16_t x = 0;
  uint16_t rows_left = h;
  uint16_t sp = 0;

  // For a tightly packed opaque canvas we can reuse the pixels already written
  // as the LZW dictionary. One 32-bit entry packs the start (20 bits) and
  // length (12 bits) of a phrase. No second frame or extra tables are needed.
  const uint32_t pixels = static_cast<uint32_t>(w) * h;
  const bool direct = !has_transparent && stride == w * 2u && pixels <= (1u << 20) &&
                      reinterpret_cast<uintptr_t>(scratch) % alignof(uint32_t) == 0;
  auto *phrases = reinterpret_cast<uint32_t *>(scratch);
  uint32_t pos = 0, previous = 0;

  while (rows_left != 0) {
    // A code needs at most 12 bits. Refill two bytes at once when possible.
    if (bit_count < code_size) {
      if (in_end - in >= 2) {
        bits |= static_cast<uint32_t>(read16(in)) << bit_count;
        in += 2;
        bit_count += 16;
      } else {
        if (in == in_end || bit_count + 8 < code_size)
          return false;
        bits |= static_cast<uint32_t>(*in++) << bit_count;
        bit_count += 8;
      }
    }
    uint16_t code = bits & mask;
    bits >>= code_size;
    bit_count -= code_size;

    if (code == clear) {
      avail = clear + 2;
      code_size = min_code + 1;
      mask = static_cast<uint16_t>((1u << code_size) - 1);
      old = -1;
      continue;
    }
    if (code == end)
      break;
    if (direct) {
      if (code > avail || (old < 0 && code >= clear))
        return false;
      // The next phrase is the previous one plus the first pixel of
      // this one. An immediate reference to it overlaps by one pixel.
      if (old >= 0 && avail < MAX_CODES) {
        phrases[avail++] = (previous << 12) | (pos - previous + 1);
        if ((avail & mask) == 0 && avail < MAX_CODES) {
          code_size++;
          mask = static_cast<uint16_t>((1u << code_size) - 1);
        }
      }
      old = code;
      previous = pos;
      if (code < clear) {
        if (code >= colors)
          return false;
        row[pos++] = palette[code];
      } else {
        const uint32_t phrase = phrases[code];
        uint32_t src = phrase >> 12;
        uint32_t n = phrase & 0xFFF;
        if (n > pixels - pos)
          return false;
        while (n-- != 0)
          row[pos++] = row[src++];
      }
      if (pos == pixels)
        return true;
      continue;
    }
    if (old < 0) {
      if (code >= clear)
        return false;
      first = static_cast<uint8_t>(code);
      stack[sp++] = first;
    } else {
      const uint16_t incoming = code;
      if (code > avail)
        return false;
      if (code == avail) {
        stack[sp++] = first;
        code = static_cast<uint16_t>(old);
      }
      while (code >= clear) {
        if (sp >= MAX_CODES - 1 || code >= avail)
          return false;
        stack[sp++] = suffix[code];
        code = prefix[code];
      }
      first = static_cast<uint8_t>(code);
      stack[sp++] = first;
      if (avail < MAX_CODES) {
        prefix[avail] = static_cast<uint16_t>(old);
        suffix[avail] = first;
        avail++;
        if ((avail & mask) == 0 && avail < MAX_CODES) {
          code_size++;
          mask = static_cast<uint16_t>((1u << code_size) - 1);
        }
      }
      code = incoming;
    }
    old = code;

    // Unwind the string onto the canvas.
    while (sp != 0 && rows_left != 0) {
      const uint8_t index = stack[--sp];
      if (index >= colors)
        return false;
      if (!has_transparent || index != transparent)
        row[x] = palette[index];
      if (++x == w) {
        x = 0;
        rows_left--;
        row = reinterpret_cast<uint16_t *>(reinterpret_cast<uint8_t *>(row) + stride);
      }
    }
    sp = 0;
  }
  return rows_left == 0;
}

}  // namespace esphome::lvgl_gif
