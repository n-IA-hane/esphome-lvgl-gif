// Paints every entry of a converted animation with the firmware decoder and
// writes the canvas after each one, so a test can compare it with a reference.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

#include "../components/lvgl_gif/gif_decoder.h"

using esphome::lvgl_gif::GifDecoder;

int main(int argc, char **argv) {
  if (argc < 4) {
    std::fprintf(stderr, "usage: %s stream.bin cycles out.raw [stride_padding]\n", argv[0]);
    return 2;
  }
  std::FILE *in = std::fopen(argv[1], "rb");
  if (in == nullptr)
    return 2;
  std::vector<uint8_t> data;
  uint8_t chunk[65536];
  size_t got;
  while ((got = std::fread(chunk, 1, sizeof(chunk), in)) > 0)
    data.insert(data.end(), chunk, chunk + got);
  std::fclose(in);

  GifDecoder decoder;
  if (!decoder.open(data.data(), data.size())) {
    std::fprintf(stderr, "open failed\n");
    return 3;
  }
  const int cycles = std::atoi(argv[2]);
  // A wider stride than the picture checks that rows are placed by stride.
  const size_t padding = argc > 4 ? static_cast<size_t>(std::atoi(argv[4])) : 0;
  const size_t stride = decoder.width() * 2u + padding;
  std::vector<uint8_t> canvas(stride * decoder.height(), 0xA5);
  std::vector<uint8_t> scratch(GifDecoder::SCRATCH_SIZE);
  std::FILE *out = std::fopen(argv[3], "wb");
  if (out == nullptr)
    return 2;
  std::printf("%u %u %u %u\n", decoder.width(), decoder.height(), decoder.forward_frames(), decoder.total_frames());
  for (int cycle = 0; cycle < cycles; cycle++) {
    for (uint16_t entry = 0; entry < decoder.total_frames(); entry++) {
      if (!decoder.paint(entry, canvas.data(), stride, scratch.data())) {
        std::fprintf(stderr, "paint failed at cycle %d entry %u\n", cycle, entry);
        return 4;
      }
      for (uint16_t y = 0; y < decoder.height(); y++)
        std::fwrite(canvas.data() + stride * y, 1, decoder.width() * 2u, out);
    }
  }
  std::fclose(out);
  return 0;
}
