"""
贪吃蛇游戏 - 使用 Python 内置的 tkinter 模块
自带背景音乐和音效！
模式：普通模式（8-bit蜂鸣） / 地狱模式（《知我》MP3 + 每3球加速10%）

依赖：pygame（pip install pygame）
无需 ffmpeg/pydub！pygame.mixer.Sound 内置 MP3 解码
"""

import tkinter as tk
import random
import winsound
import threading
import os
import struct
import io
import wave
import pygame


# ==================== 地狱模式音乐播放器 ====================

class HellMusicPlayer:
    """
    《知我》MP3 播放器 - 支持实时变速、分段循环播放
    使用 pygame.mixer.Sound 加载 MP3 → get_raw() 取 PCM → 手动重采样变速
    完全不需要 ffmpeg 或 pydub！
    """

    def __init__(self, mp3_path):
        # pygame.mixer.Sound 内置 SDL_mixer MP3 解码
        full_sound = pygame.mixer.Sound(mp3_path)
        self.raw_data = full_sound.get_raw()  # mixer 格式: 44100Hz, 16bit, stereo
        self.channels = 2
        self.sample_width = 2
        self.sample_rate = 44100
        self.total_frames = len(self.raw_data) // (self.channels * self.sample_width)

        self.playback_rate = 1.0
        self.current_frame = 0
        self.chunk_frames = int(self.sample_rate * 2)  # 每段2秒
        self._stop_event = threading.Event()
        self._paused = False
        self._thread = None
        self._current_sound = None
        self._current_channel = None

    @staticmethod
    def _resample(samples, orig_rate, target_rate):
        """最近邻重采样（改变播放速率，同时改变音高）"""
        if target_rate == orig_rate:
            return samples
        ratio = target_rate / orig_rate
        n = len(samples)
        new_len = int(n / ratio)
        result = [0] * new_len
        for i in range(new_len):
            src_idx = int(i * ratio)
            if src_idx >= n:
                src_idx = n - 1
            result[i] = samples[src_idx]
        return result

    def set_rate(self, rate):
        self.playback_rate = rate

    def start(self):
        self._stop_event.clear()
        self._paused = False
        self.current_frame = 0
        self._thread = threading.Thread(target=self._play_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        self._paused = False
        if self._current_channel:
            try:
                self._current_channel.stop()
            except Exception:
                pass
        self.current_frame = 0

    def pause(self):
        self._paused = True
        if self._current_channel:
            self._current_channel.pause()

    def resume(self):
        self._paused = False
        if self._current_channel:
            self._current_channel.unpause()

    @staticmethod
    def _raw_to_samples(raw_bytes):
        count = len(raw_bytes) // 2
        return list(struct.unpack(f"<{count}h", raw_bytes))

    @staticmethod
    def _samples_to_raw(samples):
        return struct.pack(f"<{len(samples)}h", *samples)

    def _play_chunk(self, raw_chunk, target_rate):
        samples = self._raw_to_samples(raw_chunk)
        target_sample_rate = int(self.sample_rate * target_rate)
        resampled = self._resample(samples, self.sample_rate, target_sample_rate)
        resampled_raw = self._samples_to_raw(resampled)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(self.channels)
            wf.setsampwidth(self.sample_width)
            wf.setframerate(self.sample_rate)
            wf.writeframes(resampled_raw)
        buf.seek(0)

        try:
            self._current_sound = pygame.mixer.Sound(buf)
            self._current_channel = self._current_sound.play()
        except Exception:
            self._current_sound = None
            self._current_channel = None

    def _play_loop(self):
        while not self._stop_event.is_set():
            if self._paused:
                self._stop_event.wait(0.1)
                continue

            if self.current_frame >= self.total_frames:
                self.current_frame = 0

            start = self.current_frame
            end = min(start + self.chunk_frames, self.total_frames)
            byte_start = start * self.channels * self.sample_width
            byte_end = end * self.channels * self.sample_width
            raw_chunk = self.raw_data[byte_start:byte_end]

            self._play_chunk(raw_chunk, self.playback_rate)

            # 等待播放完毕或被中断
            while self._current_channel and self._current_channel.get_busy():
                if self._stop_event.is_set():
                    self._current_channel.stop()
                    return
                if self._paused:
                    break
                self._stop_event.wait(0.05)

            if self._paused:
                continue
            self.current_frame = end


# ==================== 主游戏 ====================

class SnakeGame:
    def __init__(self):
        self.window = tk.Tk()
        self.window.title("贪吃蛇")
        self.window.resizable(False, False)

        # ---------- pygame 音频初始化 ----------
        pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=2048)

        # ---------- 游戏参数 ----------
        self.cell_size = 25
        self.width = 20
        self.height = 20
        self.canvas_width = self.width * self.cell_size
        self.canvas_height = self.height * self.cell_size

        # ---------- 顶部分数 ----------
        self.score = 0
        self.score_label = tk.Label(
            self.window,
            text=f"分数: {self.score}",
            font=("微软雅黑", 16, "bold"),
        )
        self.score_label.pack(pady=5)

        # ---------- 画布 ----------
        self.canvas = tk.Canvas(
            self.window,
            width=self.canvas_width,
            height=self.canvas_height,
            bg="#1a1a2e",
        )
        self.canvas.pack()

        # ===== 模式选择 =====
        self.mode = "normal"
        self._build_mode_ui()

        # ===== 控制按钮 =====
        self.btn_frame = tk.Frame(self.window)
        self.btn_frame.pack(pady=4)

        self.start_btn = tk.Button(
            self.btn_frame,
            text="开始游戏 / 重新开始",
            font=("微软雅黑", 12),
            command=self.start_game,
            bg="#16213e",
            fg="#e94560",
            activebackground="#0f3460",
            activeforeground="#e94560",
            relief="flat",
            padx=20,
            pady=6,
        )
        self.start_btn.pack(side="left", padx=10)

        self.pause_btn = tk.Button(
            self.btn_frame,
            text="暂停 / 继续",
            font=("微软雅黑", 12),
            command=self.toggle_pause,
            bg="#16213e",
            fg="#e94560",
            activebackground="#0f3460",
            activeforeground="#e94560",
            relief="flat",
            padx=20,
            pady=6,
        )
        self.pause_btn.pack(side="left", padx=10)

        # ---------- 操作提示 ----------
        tk.Label(
            self.window,
            text="方向键 ↑↓←→ 或 W/A/S/D 控制移动",
            font=("微软雅黑", 10),
            fg="#555",
        ).pack(pady=(2, 8))

        # ---------- 游戏状态 ----------
        self.snake = []
        self.food = None
        self.direction = "Right"
        self.next_direction = "Right"
        self.running = False
        self.paused = False
        self.game_over = False
        self.speed = 120

        # ---------- 音频 ----------
        self.music_on = True
        self.music_thread = None
        self.music_stop = threading.Event()
        self.hell_music = None
        self.hell_eat_count = 0
        self.hell_accel_level = 0

        # ---------- 键盘绑定 ----------
        for key, d in [
            ("<Up>", "Up"), ("<Down>", "Down"),
            ("<Left>", "Left"), ("<Right>", "Right"),
            ("<w>", "Up"), ("<s>", "Down"),
            ("<a>", "Left"), ("<d>", "Right"),
            ("<W>", "Up"), ("<S>", "Down"),
            ("<A>", "Left"), ("<D>", "Right"),
        ]:
            self.window.bind(key, lambda e, d=d: self.change_direction(d))

        # ---------- 初始画面 ----------
        self._update_mode_ui()
        self.draw_initial()

    # ==================== 模式 UI ====================

    def _build_mode_ui(self):
        self.mode_frame = tk.Frame(self.window)
        self.mode_frame.pack(pady=(6, 2))

        tk.Label(
            self.mode_frame,
            text="选择模式：",
            font=("微软雅黑", 12),
            fg="#aaa",
        ).pack(side="left", padx=(0, 10))

        self.normal_btn = tk.Button(
            self.mode_frame,
            text="普通模式",
            font=("微软雅黑", 11),
            command=self.set_mode_normal,
            bg="#0f3460",
            fg="#00ff88",
            activebackground="#16213e",
            activeforeground="#00ff88",
            relief="flat",
            padx=12,
            pady=4,
        )
        self.normal_btn.pack(side="left", padx=5)

        self.hell_btn = tk.Button(
            self.mode_frame,
            text="地狱模式 · 知我",
            font=("微软雅黑", 11),
            command=self.set_mode_hell,
            bg="#16213e",
            fg="#e94560",
            activebackground="#e94560",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=4,
        )
        self.hell_btn.pack(side="left", padx=5)

        self.hell_status_label = tk.Label(
            self.mode_frame,
            text="",
            font=("微软雅黑", 10),
            fg="#e94560",
        )
        self.hell_status_label.pack(side="left", padx=10)

    def set_mode_normal(self):
        if self.running and not self.game_over:
            self.end_game()
        self.mode = "normal"
        self._update_mode_ui()
        self.draw_initial()

    def set_mode_hell(self):
        if self.running and not self.game_over:
            self.end_game()
        self.mode = "hell"
        self._update_mode_ui()
        self.draw_initial()

    def _update_mode_ui(self):
        if self.mode == "normal":
            self.normal_btn.config(bg="#0f3460", fg="#00ff88")
            self.hell_btn.config(bg="#16213e", fg="#e94560")
            self.hell_status_label.config(text="")
        else:
            self.normal_btn.config(bg="#16213e", fg="#aaa")
            self.hell_btn.config(bg="#e94560", fg="#ffffff")
            self._update_hell_status()

    def _update_hell_status(self):
        if self.mode != "hell":
            self.hell_status_label.config(text="")
            return
        if not self.running or self.game_over:
            self.hell_status_label.config(text="加速: 0级 | 还需: 3 球")
            return
        balls_needed = 3 - (self.hell_eat_count % 3)
        if balls_needed == 3 and self.hell_eat_count > 0:
            balls_needed = 3
        rate = self.hell_music.playback_rate if self.hell_music else 1.0
        self.hell_status_label.config(
            text=f"加速: {self.hell_accel_level}级 | {rate:.1f}x | 还需: {balls_needed} 球"
        )

    # ==================== 音效（beep） ====================

    @staticmethod
    def play_sound_effect(freq, duration):
        def _play():
            try:
                winsound.Beep(freq, duration)
            except Exception:
                pass
        threading.Thread(target=_play, daemon=True).start()

    def play_eat_sound(self):
        if self.music_on:
            self.play_sound_effect(660, 60)
            self.window.after(60, lambda: self.play_sound_effect(880, 100))

    def play_game_over_sound(self):
        if self.music_on:
            self.play_sound_effect(440, 150)
            self.window.after(150, lambda: self.play_sound_effect(330, 150))
            self.window.after(300, lambda: self.play_sound_effect(220, 300))

    def play_start_sound(self):
        if self.music_on:
            self.play_sound_effect(523, 80)
            self.window.after(80, lambda: self.play_sound_effect(659, 80))
            self.window.after(160, lambda: self.play_sound_effect(784, 120))

    def play_turn_sound(self):
        if self.music_on:
            self.play_sound_effect(200, 30)

    # ==================== 背景音乐 ====================

    def background_music_loop(self):
        melody = [
            (523, 150), (587, 150), (659, 150), (784, 300),
            (659, 150), (523, 150), (587, 150), (659, 300),
            (523, 150), (587, 150), (659, 150), (784, 150),
            (880, 150), (784, 150), (659, 300),
            (587, 150), (523, 150), (494, 150), (440, 300),
            (494, 150), (523, 150), (587, 300),
            (523, 150), (440, 150), (440, 300),
            (392, 300),
        ]
        while not self.music_stop.is_set():
            for freq, dur in melody:
                if self.music_stop.is_set() or not self.music_on or self.paused or self.game_over:
                    break
                try:
                    winsound.Beep(freq, dur)
                except Exception:
                    pass
            if not self.music_stop.is_set() and self.music_on:
                self.music_stop.wait(0.3)

    def start_music(self):
        self.stop_music()
        if self.mode == "hell":
            self._start_hell_music()
        else:
            self.music_stop.clear()
            self.music_thread = threading.Thread(
                target=self.background_music_loop, daemon=True
            )
            self.music_thread.start()

    def _start_hell_music(self):
        possible = [
            os.path.join(os.path.dirname(__file__), "zhiwo.mp3"),
            "zhiwo.mp3",
        ]
        mp3_path = None
        for p in possible:
            if os.path.exists(p):
                mp3_path = p
                break
        if mp3_path is None:
            print("[地狱模式] 找不到 zhiwo.mp3")
            return
        try:
            self.hell_music = HellMusicPlayer(mp3_path)
            self.hell_music.playback_rate = 1.0
            self.hell_music.start()
        except Exception as e:
            print(f"[地狱模式] 加载《知我》失败: {e}")
            self.hell_music = None

    def stop_music(self):
        self.music_stop.set()
        if self.music_thread and self.music_thread.is_alive():
            self.music_thread.join(timeout=0.5)
        self.music_stop.clear()
        if self.hell_music:
            self.hell_music.stop()
            self.hell_music = None

    # ==================== 游戏核心 ====================

    def draw_initial(self):
        self.canvas.delete("all")
        for i in range(self.width):
            x = i * self.cell_size
            self.canvas.create_line(x, 0, x, self.canvas_height,
                                    fill="#16213e", dash=(1, 4))
        for j in range(self.height):
            y = j * self.cell_size
            self.canvas.create_line(0, y, self.canvas_width, y,
                                    fill="#16213e", dash=(1, 4))
        mode_text = "普通模式" if self.mode == "normal" else "地狱模式 · 知我"
        self.canvas.create_text(
            self.canvas_width / 2, self.canvas_height / 2 - 15,
            text=f"「{mode_text}」",
            font=("微软雅黑", 16), fill="#e94560",
        )
        self.canvas.create_text(
            self.canvas_width / 2, self.canvas_height / 2 + 20,
            text="点击「开始游戏」开始",
            font=("微软雅黑", 14), fill="#888",
        )

    def start_game(self):
        self.stop_music()
        self.canvas.delete("all")

        self.snake = [(self.width // 2, self.height // 2)]
        self.direction = "Right"
        self.next_direction = "Right"
        self.score = 0
        self.game_over = False
        self.paused = False
        self.running = True

        if self.mode == "hell":
            self.speed = int(120 / 0.8)   # 150 ms（普通速度的 80%）
            self.hell_eat_count = 0
            self.hell_accel_level = 0
        else:
            self.speed = 120

        self.score_label.config(text=f"分数: {self.score}")
        self.spawn_food()
        self.draw()
        self.play_start_sound()
        self._update_mode_ui()
        self.window.after(300, self.start_music)
        self.game_loop()

    def spawn_food(self):
        while True:
            fx = random.randint(0, self.width - 1)
            fy = random.randint(0, self.height - 1)
            if (fx, fy) not in self.snake:
                self.food = (fx, fy)
                break

    def change_direction(self, new_dir):
        opposites = {"Up": "Down", "Down": "Up", "Left": "Right", "Right": "Left"}
        if new_dir != opposites.get(self.direction, ""):
            if new_dir != self.next_direction:
                self.play_turn_sound()
            self.next_direction = new_dir

    def move_snake(self):
        if self.game_over or self.paused:
            return

        self.direction = self.next_direction
        hx, hy = self.snake[0]
        move = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}
        dx, dy = move[self.direction]
        new_head = (hx + dx, hy + dy)

        nx, ny = new_head
        if nx < 0 or nx >= self.width or ny < 0 or ny >= self.height:
            self.end_game()
            return

        if new_head in self.snake[:-1]:
            self.end_game()
            return

        self.snake.insert(0, new_head)

        if new_head == self.food:
            self.score += 10
            self.score_label.config(text=f"分数: {self.score}")
            self.spawn_food()
            self.play_eat_sound()

            if self.mode == "hell":
                # 地狱模式：每吃 3 个球，速度 ×0.9，音乐加速 ×1.1
                self.hell_eat_count += 1
                if self.hell_eat_count % 3 == 0:
                    self.hell_accel_level += 1
                    self.speed = max(40, int(self.speed * 0.9))
                    if self.hell_music:
                        new_rate = self.hell_music.playback_rate * 1.1
                        self.hell_music.set_rate(new_rate)
                self._update_hell_status()
            else:
                if self.speed > 60:
                    self.speed = max(60, self.speed - 2)
        else:
            self.snake.pop()

    def end_game(self):
        self.running = False
        self.game_over = True
        self.stop_music()
        self.draw()
        self.play_game_over_sound()
        self.canvas.create_text(
            self.canvas_width / 2, self.canvas_height / 2 - 20,
            text="游戏结束！", font=("微软雅黑", 24, "bold"), fill="#e94560",
        )
        self.canvas.create_text(
            self.canvas_width / 2, self.canvas_height / 2 + 20,
            text=f"最终分数: {self.score}",
            font=("微软雅黑", 16), fill="#ffffff",
        )

    def toggle_pause(self):
        if not self.running or self.game_over:
            return
        self.paused = not self.paused
        if self.paused:
            if self.mode == "hell" and self.hell_music:
                self.hell_music.pause()
            else:
                self.music_stop.set()
        else:
            self.game_loop()
            if self.mode == "hell":
                if self.hell_music:
                    self.hell_music.resume()
                else:
                    self._start_hell_music()
            else:
                self.music_stop.clear()
                self.music_thread = threading.Thread(
                    target=self.background_music_loop, daemon=True
                )
                self.music_thread.start()

    def draw(self):
        self.canvas.delete("all")

        for i in range(self.width):
            x = i * self.cell_size
            self.canvas.create_line(x, 0, x, self.canvas_height,
                                    fill="#16213e", dash=(1, 4))
        for j in range(self.height):
            y = j * self.cell_size
            self.canvas.create_line(0, y, self.canvas_width, y,
                                    fill="#16213e", dash=(1, 4))

        if self.food:
            fx, fy = self.food
            pad = 2
            self.canvas.create_oval(
                fx * self.cell_size + pad,
                fy * self.cell_size + pad,
                fx * self.cell_size + self.cell_size - pad,
                fy * self.cell_size + self.cell_size - pad,
                fill="#e94560", outline="#ff6b6b", width=2,
            )

        for i, (sx, sy) in enumerate(self.snake):
            pad = 1
            x1 = sx * self.cell_size + pad
            y1 = sy * self.cell_size + pad
            x2 = sx * self.cell_size + self.cell_size - pad
            y2 = sy * self.cell_size + self.cell_size - pad
            if i == 0:
                color, oc = "#00ff88", "#00cc66"
            else:
                ratio = i / len(self.snake) if len(self.snake) > 1 else 0
                r, g, b = 0, int(255 - ratio * 100), int(136 - ratio * 80)
                color = f"#{r:02x}{g:02x}{b:02x}"
                oc = f"#{r:02x}{max(0,g-40):02x}{max(0,b-40):02x}"
            self.canvas.create_rectangle(x1, y1, x2, y2,
                                         fill=color, outline=oc, width=1)

        if self.mode == "hell" and self.running and not self.game_over:
            remaining = 3 - (self.hell_eat_count % 3)
            if remaining == 3 and self.hell_eat_count > 0:
                remaining = 3
            rate = self.hell_music.playback_rate if self.hell_music else 1.0
            self.canvas.create_text(
                10, 10,
                text=f"⚡ Lv{self.hell_accel_level} | {rate:.1f}x | 下轮: {remaining}球",
                font=("微软雅黑", 9), fill="#ffcc00", anchor="nw",
            )

    def game_loop(self):
        if not self.running or self.game_over:
            return
        if self.paused:
            return
        self.move_snake()
        self.draw()
        if self.running and not self.game_over and not self.paused:
            self.window.after(self.speed, self.game_loop)

    def run(self):
        self.window.protocol("WM_DELETE_WINDOW", self._on_close)
        self.window.mainloop()

    def _on_close(self):
        self.stop_music()
        self.window.destroy()


if __name__ == "__main__":
    SnakeGame().run()