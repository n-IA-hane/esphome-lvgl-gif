#pragma once
// Test helper: save what LVGL draws for one object, as raw RGB565 rows.
#include <cstdio>
#include <lvgl.h>

inline uint16_t g_max_entry = 0;

inline bool snap(lv_obj_t *obj, const char *path) {
  lv_draw_buf_t *shot = lv_snapshot_take(obj, LV_COLOR_FORMAT_RGB565);
  if (shot == nullptr)
    return false;
  FILE *out = fopen(path, "wb");
  if (out != nullptr) {
    uint16_t dims[2] = {(uint16_t) shot->header.w, (uint16_t) shot->header.h};
    fwrite(dims, 2, 2, out);
    for (uint32_t y = 0; y < shot->header.h; y++)
      fwrite(shot->data + shot->header.stride * y, 1, shot->header.w * 2u, out);
    fclose(out);
  }
  lv_draw_buf_destroy(shot);
  return out != nullptr;
}
