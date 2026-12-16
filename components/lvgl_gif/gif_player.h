// From https://github.com/n-IA-hane/esphome-lvgl-gif
// If my work has helped you, please consider a donation.
// Your support helps me maintain this project and build new ones.
// https://github.com/sponsors/n-IA-hane

#pragma once

#include "esphome/core/defines.h"

#ifdef USE_LVGL

#include "esphome/components/lvgl/lvgl_esphome.h"
#include "gif_decoder.h"

namespace esphome::lvgl_gif {

// One converted animation stored in flash.
class GifAnimation {
 public:
  GifAnimation(const uint8_t *data, size_t size) : data(data), size(size) {}
  const uint8_t *data;
  size_t size;
};

enum GifMode : uint8_t {
  GIF_MODE_LOOP,       // first to last, then start again
  GIF_MODE_PING_PONG,  // first to last, then back to the first
  GIF_MODE_ONCE,       // first to last, then stop on the last frame
};

// An LVGL image that plays a GifAnimation.
class GifPlayer : public lvgl::LvCompound {
 public:
  ~GifPlayer() override;
  void set_obj(lv_obj_t *lv_obj) override;

  // Show another animation from its first frame. Keeps speed, mode and delays.
  void set_src(const GifAnimation *animation);
  // 1.0 plays at the speed stored in the file, 2.0 twice as fast, 0.5 at half speed.
  void set_speed(float speed);
  float get_speed() const { return this->speed_; }
  void set_mode(GifMode mode);
  GifMode get_mode() const { return this->mode_; }
  // How many cycles to play before stopping; 0 plays forever.
  void set_repeat_count(uint16_t count) { this->repeat_count_ = count; }
  // Extra time to rest on the first frame before each new cycle, and on the last frame.
  void set_start_delay(uint32_t ms) { this->start_delay_ = ms; }
  void set_end_delay(uint32_t ms) { this->end_delay_ = ms; }
  // Keep decoding while the widget is hidden. Off by default to save CPU.
  void set_play_hidden(bool play_hidden) { this->play_hidden_ = play_hidden; }

  void play();     // continue from the current frame
  void pause();    // freeze on the current frame
  void stop();     // go back to the first frame and freeze
  void restart();  // play again from the first frame
  bool is_playing() const { return this->playing_; }
  // Position in play order: 0 is the first frame; the walk back continues the count.
  uint16_t get_frame() const { return this->entry_; }

 protected:
  static void timer_cb(lv_timer_t *timer);
  static void delete_cb(lv_event_t *event);
  void tick_();
  bool show_(uint16_t entry);
  void schedule_(uint16_t entry);
  void release_();

  GifDecoder decoder_;
  lv_draw_buf_t *canvas_{nullptr};
  lv_timer_t *timer_{nullptr};
  float speed_{1.0f};
  uint32_t start_delay_{0};
  uint32_t end_delay_{0};
  uint16_t entry_{0};
  uint16_t repeat_count_{0};
  uint16_t cycles_{0};
  GifMode mode_{GIF_MODE_LOOP};
  bool frame_valid_{false};
  bool playing_{true};
  bool finished_{false};
  bool warned_{false};
  bool play_hidden_{false};
};

}  // namespace esphome::lvgl_gif

#endif  // USE_LVGL
