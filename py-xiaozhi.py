#!/usr/bin/python
# -*- coding: UTF-8 -*-

"""小智语音助手（WebSocket 版，支持断线自动重连）

官方 api.tenclass.net 已不再为这类设备提供 MQTT 接入，本版本改用
wss://api.tenclass.net/xiaozhi/v1/ 的 WebSocket 协议：
  - 控制消息：JSON 文本帧
  - 音频数据：Opus 二进制帧（上行 16kHz，下行以服务器下发采样率为准）
  - 连接断开后自动重连，并重新完成 hello 握手
"""

import json
import os
import queue
import sys
import threading
import time
import uuid

import pyaudio
import requests
import websocket
from colorama import init, Fore, Style

# 初始化colorama
init()

# 颜色常量定义（必须在使用前定义）
COLORS = {
    'USER_INPUT': Fore.GREEN,
    'SYSTEM_STATUS': Fore.LIGHTBLACK_EX,
    'AI_RESPONSE': Fore.BLUE,
    'ERROR': Fore.RED,
    'RESET': Style.RESET_ALL,
}

# 状态图标
ICONS = {
    'RECORDING': '🎤',
    'THINKING': '💭',
    'PLAYING': '▶',
    'PAUSED': '⏸',
    'RECOGNIZED': '✓',
    'AI': '🤖',
}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OTA_VERSION_URL = 'https://api.tenclass.net/xiaozhi/ota/'
DEFAULT_WS_URL = 'wss://api.tenclass.net/xiaozhi/v1/'
DEFAULT_TOKEN = 'test-token'


# 检查opus.dll：依次在程序目录、Python 安装目录、System32 中查找
def check_opus_dll():
    candidates = [
        os.path.join(BASE_DIR, 'opus.dll'),
        os.path.join(sys.prefix, 'opus.dll'),
        os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'opus.dll'),
    ]
    for p in candidates:
        if os.path.exists(p):
            d = os.path.dirname(p)
            if d not in os.environ.get('PATH', '').split(os.pathsep):
                os.environ['PATH'] = d + os.pathsep + os.environ.get('PATH', '')
            return True
    print(f"{COLORS['ERROR']}错误：未找到opus.dll文件！{COLORS['RESET']}")
    print(f"{COLORS['SYSTEM_STATUS']}请将opus.dll文件复制到程序目录或 C:\\Windows\\System32 目录下{COLORS['RESET']}")
    print(f"{COLORS['SYSTEM_STATUS']}下载地址：https://github.com/QiKeO/py-xiaozhi{COLORS['RESET']}")
    return False


if sys.platform == 'win32' and not check_opus_dll():
    sys.exit(1)

import opuslib
from pynput import keyboard as pynput_keyboard


def get_or_create_device_id():
    """获取或创建设备唯一标识"""
    config_file = os.path.join(BASE_DIR, 'device_config.json')
    if os.path.exists(config_file):
        with open(config_file, 'r', encoding='utf-8') as f:
            config = json.load(f)
        return config['device_id'], config['mac_addr']

    device_id = str(uuid.uuid4())
    mac_parts = [format(uuid.uuid4().int >> i & 0xFF, '02x') for i in (40, 32, 24, 16, 8, 0)]
    mac_addr = ':'.join(mac_parts)

    config = {'device_id': device_id, 'mac_addr': mac_addr}
    with open(config_file, 'w', encoding='utf-8') as f:
        json.dump(config, f)

    return device_id, mac_addr


DEVICE_ID, MAC_ADDR = get_or_create_device_id()

# 设备信息，OTA 接口用于识别设备
OTA_POST_DATA = {
    "flash_size": 16777216,
    "minimum_free_heap_size": 8318916,
    "mac_address": MAC_ADDR,
    "chip_model_name": "esp32s3",
    "chip_info": {"model": 9, "cores": 2, "revision": 2, "features": 18},
    "application": {
        "name": "xiaozhi",
        "version": "0.9.9",
        "compile_time": "Jan 22 2025T20:40:23Z",
        "idf_version": "v5.3.2-dirty",
        "elf_sha256": "22986216df095587c42f8aeb06b239781c68ad8df80321e260556da7fcf5f522",
    },
    "partition_table": [
        {"label": "nvs", "type": 1, "subtype": 2, "address": 36864, "size": 16384},
        {"label": "otadata", "type": 1, "subtype": 0, "address": 53248, "size": 8192},
        {"label": "phy_init", "type": 1, "subtype": 1, "address": 61440, "size": 4096},
        {"label": "model", "type": 1, "subtype": 130, "address": 65536, "size": 983040},
        {"label": "storage", "type": 1, "subtype": 130, "address": 1048576, "size": 1048576},
        {"label": "factory", "type": 0, "subtype": 0, "address": 2097152, "size": 4194304},
        {"label": "ota_0", "type": 0, "subtype": 16, "address": 6291456, "size": 4194304},
        {"label": "ota_1", "type": 0, "subtype": 17, "address": 10485760, "size": 4194304},
    ],
    "ota": {"label": "factory"},
    "board": {
        "type": "bread-compact-wifi",
        "ssid": "mzy",
        "rssi": -58,
        "channel": 6,
        "ip": "192.168.124.38",
        "mac": "cc:ba:97:20:b4:bc",
    },
}

audio = None
ws = None
ws_lock = threading.Lock()
send_lock = threading.Lock()
connected = threading.Event()
play_queue = queue.Queue()
session_id = None
listen_state = 'stop'
tts_state = None
key_state = 'release'
running = True
play_sample_rate = 24000
last_ws_url = DEFAULT_WS_URL
last_ws_token = DEFAULT_TOKEN


def status(msg):
    print(f"{COLORS['SYSTEM_STATUS']}{msg}{COLORS['RESET']}")


def get_ota_config():
    """向 OTA 接口查询 websocket 接入地址与 token，失败时沿用上次配置"""
    global last_ws_url, last_ws_token
    headers = {'Device-Id': MAC_ADDR, 'Content-Type': 'application/json'}
    try:
        resp = requests.post(OTA_VERSION_URL, headers=headers,
                             data=json.dumps(OTA_POST_DATA), timeout=15)
        resp.raise_for_status()
        cfg = resp.json().get('websocket') or {}
        if cfg.get('url'):
            last_ws_url = cfg['url']
        if cfg.get('token'):
            last_ws_token = cfg['token']
    except Exception as e:
        status(f"获取服务器配置失败，沿用上次配置：{e}")
    return last_ws_url, last_ws_token


def do_connect():
    """建立连接并完成 hello 握手"""
    global session_id, play_sample_rate

    url, token = get_ota_config()
    status(f"正在连接 {url}")

    w = websocket.create_connection(
        url,
        header=[
            'Authorization: Bearer ' + token,
            'Protocol-Version: 1',
            'Device-Id: ' + MAC_ADDR,
            'Client-Id: ' + DEVICE_ID,
        ],
        timeout=15,
        enable_multithread=True,
        ping_interval=30,
        ping_timeout=10,
    )
    w.settimeout(15)
    w.send(json.dumps({
        'type': 'hello',
        'version': 3,
        'transport': 'websocket',
        'audio_params': {'format': 'opus', 'sample_rate': 16000,
                         'channels': 1, 'frame_duration': 60},
    }, ensure_ascii=False))

    deadline = time.time() + 15
    while time.time() < deadline:
        msg = w.recv()
        if isinstance(msg, bytes):
            continue
        data = json.loads(msg)
        if data.get('type') == 'hello':
            session_id = data.get('session_id')
            params = data.get('audio_params') or {}
            play_sample_rate = int(params.get('sample_rate', 24000))
            return w
    raise TimeoutError('等待 hello 响应超时')


def handle_disconnect(w):
    """连接失效时统一清理状态"""
    global ws, session_id, listen_state

    connected.clear()
    with ws_lock:
        if ws is w:
            ws = None
    try:
        w.close()
    except Exception:
        pass

    session_id = None
    listen_state = 'stop'
    drain_play_queue()


def drain_play_queue():
    while True:
        try:
            play_queue.get_nowait()
        except queue.Empty:
            return


def send_json(payload):
    w = ws
    if w is None or not connected.is_set():
        return False
    try:
        with send_lock:
            w.send(json.dumps(payload, ensure_ascii=False))
        return True
    except Exception as e:
        print(f"{COLORS['ERROR']}发送消息失败：{e}{COLORS['RESET']}")
    handle_disconnect(w)
    return False


def send_audio_frame(data):
    w = ws
    if w is None or not connected.is_set():
        return False
    try:
        with send_lock:
            w.send(data, opcode=websocket.ABNF.OPCODE_BINARY)
        return True
    except Exception:
        handle_disconnect(w)
        return False


def handle_message(msg):
    global session_id, tts_state

    msg_type = msg.get('type')

    if msg_type == 'stt':
        print(f"{COLORS['USER_INPUT']}{ICONS['RECOGNIZED']} 已识别：{msg.get('text', '')}{COLORS['RESET']}")

    elif msg_type == 'tts':
        tts_state = msg.get('state')
        text = msg.get('text', '')
        if tts_state == 'sentence_start':
            if '验证码' in text:
                print(f"{COLORS['AI_RESPONSE']}{ICONS['AI']} 小智：{text}{COLORS['RESET']}")
                print(f"\n{COLORS['SYSTEM_STATUS']}📱 请访问控制台: https://xiaozhi.me/console/devices{COLORS['RESET']}")
                print(f"{COLORS['SYSTEM_STATUS']}✨ 完成设备添加后,请重启程序{COLORS['RESET']}\n")
            else:
                print(f"{COLORS['AI_RESPONSE']}{ICONS['AI']} 小智：{text}{COLORS['RESET']}")
        elif tts_state == 'start':
            print(f"{COLORS['SYSTEM_STATUS']}{ICONS['PLAYING']} 开始播放{COLORS['RESET']}")
        elif tts_state == 'stop':
            print(f"{COLORS['SYSTEM_STATUS']}{ICONS['PAUSED']} 播放结束{COLORS['RESET']}")

    elif msg_type == 'llm':
        if msg.get('emotion'):
            print(f"{COLORS['AI_RESPONSE']}{msg.get('text', '')} ({msg['emotion']}){COLORS['RESET']}")

    elif msg_type == 'hello':
        session_id = msg.get('session_id')
        status(f"会话已建立：{session_id}")

    elif msg_type == 'goodbye':
        status("会话结束")


def recv_loop():
    while running:
        w = ws
        if w is None:
            time.sleep(0.2)
            continue
        try:
            w.settimeout(30)
            msg = w.recv()
        except websocket.WebSocketTimeoutException:
            continue
        except Exception as e:
            if running:
                status(f"连接已断开：{e}")
            handle_disconnect(w)
            continue

        if isinstance(msg, bytes):
            if not msg:
                if running:
                    status("连接已关闭")
                handle_disconnect(w)
                continue
            play_queue.put(msg)
            continue

        if not msg:
            continue
        try:
            handle_message(json.loads(msg))
        except Exception:
            pass


def record_loop():
    encoder = opuslib.Encoder(16000, 1, opuslib.APPLICATION_AUDIO)
    mic = None
    while running:
        try:
            if mic is None:
                mic = audio.open(format=pyaudio.paInt16, channels=1, rate=16000,
                                 input=True, frames_per_buffer=960)
            if listen_state != 'start':
                time.sleep(0.02)
                continue
            data = mic.read(960, exception_on_overflow=False)
            send_audio_frame(encoder.encode(data, 960))
        except Exception as e:
            print(f"{COLORS['ERROR']}录音错误：{e}{COLORS['RESET']}")
            time.sleep(0.3)
    if mic is not None:
        try:
            mic.stop_stream()
            mic.close()
        except Exception:
            pass


def play_loop():
    decoder = opuslib.Decoder(play_sample_rate, 1)
    frame_size = int(60 / (1000 / play_sample_rate))
    spk = None
    while running:
        try:
            packet = play_queue.get(timeout=0.2)
        except queue.Empty:
            continue
        if packet is None:
            break
        try:
            if spk is None:
                spk = audio.open(format=pyaudio.paInt16, channels=1,
                                 rate=play_sample_rate, output=True,
                                 frames_per_buffer=frame_size)
            spk.write(decoder.decode(packet, frame_size))
        except Exception:
            pass
    if spk is not None:
        try:
            spk.stop_stream()
            spk.close()
        except Exception:
            pass


def reconnect_loop():
    global ws

    delay = 1
    while running:
        if connected.is_set():
            time.sleep(0.3)
            continue
        try:
            w = do_connect()
        except Exception as e:
            if running:
                status(f"连接失败：{e}，{delay} 秒后重试")
            time.sleep(delay)
            delay = min(delay * 2, 10)
            continue

        delay = 1
        with ws_lock:
            ws = w
        connected.set()
        status(f"连接成功，会话：{session_id}")


def on_space_key_press():
    global key_state, listen_state

    if key_state == 'press':
        return
    key_state = 'press'

    if not connected.is_set() or session_id is None:
        status("连接恢复中，请稍候再试")
        return

    if tts_state in ('start', 'sentence_start'):
        send_json({'type': 'abort'})
        drain_play_queue()
        print(f"{COLORS['SYSTEM_STATUS']}已中断当前播放{COLORS['RESET']}")

    listen_state = 'start'
    send_json({'session_id': session_id, 'type': 'listen',
               'state': 'start', 'mode': 'manual'})
    print(f"{COLORS['SYSTEM_STATUS']}{ICONS['RECORDING']} 正在聆听...{COLORS['RESET']}")


def on_space_key_release():
    global key_state, listen_state

    if key_state != 'press':
        return
    key_state = 'release'

    if listen_state == 'start':
        listen_state = 'stop'
        send_json({'session_id': session_id, 'type': 'listen', 'state': 'stop'})
        print(f"{COLORS['SYSTEM_STATUS']}{ICONS['THINKING']} 正在处理...{COLORS['RESET']}")


def on_press(key):
    if key == pynput_keyboard.Key.space:
        on_space_key_press()


def on_release(key):
    if key == pynput_keyboard.Key.space:
        on_space_key_release()
    if key == pynput_keyboard.Key.esc:
        print(f"\n{COLORS['SYSTEM_STATUS']}👋 感谢使用小智语音助手，再见！{COLORS['RESET']}")
        return False


def run():
    global audio, running

    print(f"\n{COLORS['AI_RESPONSE']}欢迎使用小智语音助手！{COLORS['RESET']}")
    print(f"{COLORS['SYSTEM_STATUS']}系统正在初始化...{COLORS['RESET']}")

    audio = pyaudio.PyAudio()

    try:
        audio.get_default_input_device_info()
    except Exception:
        print(f"{COLORS['ERROR']}错误：未检测到麦克风设备{COLORS['RESET']}")
        return
    try:
        audio.get_default_output_device_info()
    except Exception:
        print(f"{COLORS['ERROR']}错误：未检测到扬声器设备{COLORS['RESET']}")
        return

    threading.Thread(target=recv_loop, daemon=True).start()
    threading.Thread(target=play_loop, daemon=True).start()
    threading.Thread(target=record_loop, daemon=True).start()
    threading.Thread(target=reconnect_loop, daemon=True).start()

    print(f"\n{COLORS['SYSTEM_STATUS']}✨ 系统已准备就绪！{COLORS['RESET']}")
    print(f"{COLORS['SYSTEM_STATUS']}📢 按住空格键开始对话，松开等待回复{COLORS['RESET']}")
    print(f"{COLORS['SYSTEM_STATUS']}❌ 按ESC键退出程序{COLORS['RESET']}\n")

    listener = pynput_keyboard.Listener(on_press=on_press, on_release=on_release)
    listener.start()
    listener.join()

    running = False
    w = ws
    if w is not None:
        try:
            w.close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print(f"\n{COLORS['SYSTEM_STATUS']}👋 感谢使用小智语音助手，再见！{COLORS['RESET']}")
    except Exception as e:
        print(f"{COLORS['ERROR']}程序启动失败：{e}{COLORS['RESET']}")
    finally:
        if audio:
            audio.terminate()