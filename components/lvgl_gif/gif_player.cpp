// From https://github.com/n-IA-hane/esphome-lvgl-gif
// If my work has helped you, please consider a donation.
// Your support helps me maintain this project and build new ones.
// https://github.com/sponsors/n-IA-hane

#include "gif_player.h"

#ifdef USE_LVGL

#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"

// lv_image_cache_drop() tells LVGL that the pixels behind an image source
// changed. LVGL's own widgets use it, but 9.x only declares it here.
#include <lvgl_private.h>

namespace esphome::lvgl_gif {

static const char *const TAG = "lvgl_gif";

// The LZW tables are only used while a frame is being painted, and painting
// always happens on the LVGL thread, so every player shares one set.
static uint8_t *scratch() {
  static uint8_t *buffer = nullptr;
  if (buffer == nullptr) {
    RAMAllocator<uint8_t> allocator;
    buffer = allocator.allocate(GifDecoder::SCRATCH_SIZE);
  }
  return buffer;
}

GifPlayer::~GifPlayer() { this->release_(); }

void GifPlayer::set_obj(lv_obj_t *lv_obj) {
  LvCompound::set_obj(lv_obj);
  lv_obj_add_event_cb(lv_obj, delete_cb, LV_EVENT_DELETE, this);
}

void GifPlayer::delete_cb(lv_event_t *event) {
  auto *self = static_cast<GifPlayer *>(lv_event_get_user_data(event));
  self->release_();
  self->obj = nullptr;
}

void GifPlayer::release_() {
  if (this->timer_ != nullptr) {
    lv_timer_delete(this->timer_);
    this->timer_ = nullptr;
  }
  if (this->canvas_ != nullptr) {
    lv_image_cache_drop(this->canvas_);
    lv_draw_buf_destroy(this->canvas_);
    this->canvas_ = nullptr;
  }
}

void GifPlayer::set_src(const GifAnimation *animation) {
  if (this->obj == nullptr)
    return;
  GifDecoder next;
  if (animation == nullptr || !next.open(animation->data, animation->size)) {
    ESP_LOGE(TAG, "Not a valid animation");
    return;
  }
  // Reuse the canvas when the new animation has the same size.
  if (this->canvas_ == nullptr || next.width() != this->decoder_.width() || next.height() != this->decoder_.height()) {
    lv_image_set_src(this->obj, nullptr);
    if (this->canvas_ != nullptr) {
      lv_image_cache_drop(this->canvas_);
      lv_draw_buf_destroy(this->canvas_);
    }
    this->canvas_ = lv_draw_buf_create(next.width(), next.height(), LV_COLOR_FORMAT_RGB565, LV_STRIDE_AUTO);
    if (this->canvas_ == nullptr) {
      this->decoder_ = GifDecoder();
      ESP_LOGE(TAG, "No memory for a %ux%u animation", next.width(), next.height());
      return;
    }
    lv_draw_buf_clear(this->canvas_, nullptr);
  }
  this->decoder_ = next;
  if (this->timer_ == nullptr)
    this->timer_ = lv_timer_create(timer_cb, 1000, this);
  this->cycles_ = 0;
  this->finished_ = false;
  this->warned_ = false;
  if (!this->show_(0))
    return;
  lv_image_set_src(this->obj, this->canvas_);
  this->schedule_(0);
}

void GifPlayer::set_speed(float speed) {
  if (!(speed > 0.0f))
    return;
  this->speed_ = speed;
  if (this->timer_ != nullptr && this->decoder_.is_open())
    this->schedule_(this->entry_);
}

void GifPlayer::set_mode(GifMode mode) { this->mode_ = mode; }

void GifPlayer::play() {
  // Playing an animation that already ran to its end starts it again.
  if (this->finished_) {
    this->restart();
    return;
  }
  this->playing_ = true;
  if (this->timer_ != nullptr && this->decoder_.is_open())
    this->schedule_(this->entry_);
}

void GifPlayer::pause() {
  this->playing_ = false;
  if (this->timer_ != nullptr)
    lv_timer_pause(this->timer_);
}

void GifPlayer::stop() {
  this->pause();
  this->cycles_ = 0;
  this->finished_ = false;
  if (this->decoder_.is_open() && (!this->frame_valid_ || this->entry_ != 0))
    this->show_(0);
}

void GifPlayer::restart() {
  this->cycles_ = 0;
  this->finished_ = false;
  this->playing_ = true;
  // A finite ping-pong cycle already ended on frame zero. Restart its
  // timer without decoding or invalidating an identical full canvas.
  if (this->decoder_.is_open() && ((this->frame_valid_ && this->entry_ == 0) || this->show_(0)))
    this->schedule_(0);
}

void GifPlayer::schedule_(uint16_t entry) {
  auto period = static_cast<uint32_t>(this->decoder_.delay_ms(entry) / this->speed_);
  // Rests are plain times chosen by the user, so the speed does not stretch them.
  if (entry == 0 && this->cycles_ != 0)
    period += this->start_delay_;
  if (entry == this->decoder_.forward_frames() - 1)
    period += this->end_delay_;
  lv_timer_set_period(this->timer_, period == 0 ? 1 : period);
  // A single picture has nothing to step to, so its timer never needs to run.
  if (this->playing_ && this->decoder_.total_frames() > 1) {
    lv_timer_resume(this->timer_);
    lv_timer_reset(this->timer_);
  } else {
    lv_timer_pause(this->timer_);
  }
}

bool GifPlayer::show_(uint16_t entry) {
  this->frame_valid_ = false;
  uint8_t *tables = scratch();
  if (tables == nullptr || this->canvas_ == nullptr)
    return false;
  const uint32_t start = micros();
  if (!this->decoder_.paint(entry, this->canvas_->data, this->canvas_->header.stride, tables)) {
    ESP_LOGE(TAG, "Frame %u is damaged; stopping", entry);
    this->pause();
    return false;
  }
  ESP_LOGV(TAG, "Frame %u painted in %u us", entry, static_cast<unsigned>(micros() - start));
  this->entry_ = entry;
  this->frame_valid_ = true;
  lv_draw_buf_flush_cache(this->canvas_, nullptr);
  lv_image_cache_drop(this->canvas_);
  lv_obj_invalidate(this->obj);
  return true;
}

void GifPlayer::timer_cb(lv_timer_t *timer) { static_cast<GifPlayer *>(lv_timer_get_user_data(timer))->tick_(); }

void GifPlayer::tick_() {
  if (this->obj == nullptr || !this->decoder_.is_open())
    return;
  // A hidden animation keeps its place and costs nothing until it is shown again.
  if (!this->play_hidden_ && !lv_obj_is_visible(this->obj))
    return;

  const uint16_t forward = this->decoder_.forward_frames();
  // Frames past the forward pass are the walk back. Once started it has to be
  // finished, because each of its frames only makes sense after the one before.
  const bool walking_back = this->entry_ >= forward;
  const bool ping_pong = this->mode_ == GIF_MODE_PING_PONG && this->decoder_.has_reverse();
  if (this->mode_ == GIF_MODE_PING_PONG && !ping_pong && !this->warned_) {
    // Said once, at the point where the walk back would have started.
    this->warned_ = true;
    ESP_LOGW(TAG, "This animation was built without its walk back (ping_pong: true); it loops instead");
  }
  const uint16_t last = (ping_pong || walking_back) ? this->decoder_.total_frames() - 1 : forward - 1;

  if (this->entry_ < last) {
    if (this->show_(this->entry_ + 1))
      this->schedule_(this->entry_);
    return;
  }

  // One cycle is complete.
  this->cycles_++;
  const bool done = this->mode_ == GIF_MODE_ONCE || (this->repeat_count_ != 0 && this->cycles_ >= this->repeat_count_);
  if (done) {
    // A ping-pong comes to rest where it started; the other modes on the last frame.
    if (walking_back)
      this->show_(0);
    this->pause();
    this->finished_ = true;
    lv_obj_send_event(this->obj, LV_EVENT_READY, nullptr);
    return;
  }
  if (this->show_(0))
    this->schedule_(0);
}

}  // namespace esphome::lvgl_gif

#endif  // USE_LVGL
