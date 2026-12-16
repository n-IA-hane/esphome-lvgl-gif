// From https://github.com/n-IA-hane/esphome-lvgl-gif
// If my work has helped you, please consider a donation.
// Your support helps me maintain this project and build new ones.
// https://github.com/sponsors/n-IA-hane

#pragma once

#include <cstddef>
#include <cstdint>

namespace esphome::lvgl_gif {

// Reads the play stream produced by encoder.py and paints frames, in play
// order, onto an RGB565 canvas owned by the caller. It has no LVGL or ESPHome
// dependencies so it can be tested on a PC.
class GifDecoder {
 public:
  // Shared space for either 4096 packed phrases or prefix, suffix and unwind stack.
  static constexpr size_t SCRATCH_SIZE = 4096 * 2 + 4096 + 4096;

  // Returns false when the data is not a stream this decoder understands.
  bool open(const uint8_t *data, size_t size);
  bool is_open() const { return this->data_ != nullptr; }

  uint16_t width() const { return this->width_; }
  uint16_t height() const { return this->height_; }
  // Frames in the forward pass, and in the whole stream including the walk back.
  uint16_t forward_frames() const { return this->forward_frames_; }
  uint16_t total_frames() const { return this->total_frames_; }
  bool has_reverse() const { return this->total_frames_ > this->forward_frames_; }
  uint16_t delay_ms(uint16_t entry) const;

  // Paint one entry. Entries must be painted in order, except that entry 0 may
  // follow any entry. `stride` is the canvas row length in bytes and `scratch`
  // must hold SCRATCH_SIZE bytes. Returns false on corrupt data.
  bool paint(uint16_t entry, uint8_t *canvas, size_t stride, uint8_t *scratch) const;

 protected:
  const uint8_t *data_{nullptr};
  size_t size_{0};
  uint16_t width_{0};
  uint16_t height_{0};
  uint16_t total_frames_{0};
  uint16_t forward_frames_{0};
};

}  // namespace esphome::lvgl_gif
