import time
import board
import busio

import audiobusio
import audiocore
import audiomixer
import audiomp3

from digitalio import DigitalInOut, Pull, Direction
import storage
import sdcardio


# === Playback State ===
class PlaybackState:
    STOPPED = 0
    PLAYING = 1
    PAUSED = 2


# === Hardware Abstraction ===
class Hardware:
    def __init__(self):
        self.init_sdcard()
        self.init_audio()
        self.init_button()
    
    def init_sdcard(self, max_retries=3, delay=0.5):       
        spi = busio.SPI(board.GP10, board.GP11, board.GP12) # Most boards use this config      
        
        if spi.try_lock():
            print(f"✅ SPI acquired: {spi}")
            spi.configure()  # optional
            spi.unlock()
        else:
            print(f"❌ SPI busy")

        cs = DigitalInOut(board.GP13)
        cs.direction = Direction.INPUT
        print(f"📎 CS idle state: {cs.value}")
        cs.deinit()
        

#         print("🔁 Pulsing CS pin to test SD socket responsiveness...")
#         cs_pulse = DigitalInOut(board.GP13)
#         cs_pulse.direction = Direction.OUTPUT
# 
#         for i in range(100):  # 10 pulses = ~2 seconds at 200ms intervals
#             cs_pulse.value = False
#             time.sleep(0.1)
#             cs_pulse.value = True
#             time.sleep(0.1)
# 
#         cs_pulse.deinit()
#         print("✅ CS pulse test complete.")




        for attempt in range(1, max_retries + 1):
            try:
                print(f"📀 Attempting SD card mount (try {attempt})...")
                sdcard = sdcardio.SDCard(spi, board.GP13)
                vfs = storage.VfsFat(sdcard)
                storage.mount(vfs, "/sd")
                print("✔ SD card mounted.")
                return  # Success
            except OSError as e:
                print(f"⚠️ SD card mount failed (try {attempt}): {e}")
                time.sleep(delay)

        print("❌ Failed to initialize SD card after retries.")

#     def init_sdcard(self):
#         spi = busio.SPI(board.GP10, board.GP11, board.GP12)
#         sdcard = sdcardio.SDCard(spi, board.GP13)
#         vfs = storage.VfsFat(sdcard)
#         storage.mount(vfs, "/sd")
#         print("✔ SD card mounted.")

    def init_audio(self):
        self.audio_out = audiobusio.I2SOut(board.GP0, board.GP1, board.GP2)
        self.audio_shutdown = DigitalInOut(board.GP8)
        self.audio_shutdown.direction = Direction.OUTPUT
        self.audio_shutdown.value = False  # Amp starts disabled

    def init_button(self):
        self.button = DigitalInOut(board.GP9)
        self.button.switch_to_input(pull=Pull.UP)

    def enable_amp(self):
        self.audio_shutdown.value = True

    def disable_amp(self):
        self.audio_shutdown.value = False


# === Audio Controller ===
class AudioController:
    def __init__(self, audio_out):
        self.audio_out = audio_out
        self.decoder = None
        self.state = PlaybackState.STOPPED
        # Add volume levels (and index) for button press volume control cycling
        self.volume_levels = [0.2, 0.4, 0.6, 0.8, 1.0]
        self.volume_index = 4
        self.volume = 1  # Default power on volume level
        self.mixer = audiomixer.Mixer(voice_count=1, sample_rate=44100, channel_count=1,
                         bits_per_sample=16, samples_signed=True)
        print(f"🔊 Default volume set to: {self.volume:.1f}")


    def start_track(self, filename):
        print(f"▶ Starting: {filename}")
        if self.audio_out.playing or self.state == PlaybackState.PAUSED:
            print("Cleaning up existing audio player")
            self.audio_out.stop()

        if self.decoder:
            print("Cleaning up existing audio decoder")
            try:
                self.decoder.file.close()
            except AttributeError as e:
#                 print(f"Error while closing decoder {e}")
                pass
            self.decoder = None

        self.decoder = audiocore.WaveFile(open(filename, "rb"))
#         self.decoder = audiomp3.MP3Decoder(open(filename, "rb"))
        
        # Attach mixer to audio_out if not already playing
        if not self.audio_out.playing:
            self.audio_out.play(self.mixer)
        
        # Play through mixer voice
        self.mixer.voice[0].play(self.decoder, loop=True)
        self.mixer.voice[0].level = self.volume  # Set volume (e.g. 0.5)
        
        self.state = PlaybackState.PLAYING


    def pause(self):
        if self.is_playing():
            self.audio_out.pause()
            self.state = PlaybackState.PAUSED
            print("⏸ Paused")

    def resume(self):
        if self.state == PlaybackState.PAUSED:
            self.audio_out.resume()
            self.state = PlaybackState.PLAYING
            print("⏵ Resumed")

    def stop(self):
        if self.is_playing() or self.state == PlaybackState.PAUSED:
            self.audio_out.stop()
        self.decoder = None
        self.state = PlaybackState.STOPPED
        print("⏹ Stopped")

    def change_volume(self):
        self.volume_index = (self.volume_index + 1) % len(self.volume_levels)
        self.volume = self.volume_levels[self.volume_index]
        self.mixer.voice[0].level = self.volume
        print(f"🔊 Volume set to: {self.volume:.1f}")
        
    def is_playing(self):
        # Assumes mixer-based architecture
        return any(voice.playing for voice in self.mixer.voice)


# === Main Loop ===
def run(hw: Hardware, audio_ctl: AudioController):
    debounce = 0.05
    last_state = True
    press_start = None

    while True:
        current_state = hw.button.value
        now = time.monotonic()

        if not current_state and last_state:
            press_start = now

        if current_state and not last_state and press_start:
            duration = now - press_start
            print(f"🔘 Button press duration: {duration:.2f}s")

            # Short press: Pause or resume audio playback
            if duration < 0.5:
                if audio_ctl.state == PlaybackState.STOPPED:
                    audio_ctl.start_track("/sd/rain_2.wav")
                    hw.enable_amp()
                elif audio_ctl.state == PlaybackState.PLAYING:
                    hw.disable_amp()
                    audio_ctl.pause()
                elif audio_ctl.state == PlaybackState.PAUSED:
                    audio_ctl.resume()
                    hw.enable_amp()
            # Medium press: toggle volume
            elif 2.0 <= duration < 3.0:
                audio_ctl.change_volume()
            # Long press: Reset/restart audio playback
            elif duration >= 5.0:
                hw.disable_amp()
                audio_ctl.stop()

            press_start = None

        last_state = current_state

        # Stop playback if track ends
        if audio_ctl.state == PlaybackState.PLAYING and not audio_ctl.is_playing():
            print("🔁 Looping audio...")
            audio_ctl.stop()
            hw.disable_amp()
            time.sleep(0.5)
            audio_ctl.start_track("/sd/rain_2.wav")
            hw.enable_amp()

        time.sleep(debounce)


# === Entry Point ===
print("🔧 Initializing hardware...")
hw = Hardware()
audio_ctl = AudioController(hw.audio_out)

print("🎶 Ready. Press the button to control playback.")
run(hw, audio_ctl)
