# 小智语音助手

一个基于云端 AI 的智能语音交互助手，支持实时对话。

## 主要功能

- 🎤 实时语音对话
- 🤖 智能 AI 回复
- 🔐 加密数据传输
- 🎵 语音播放

## 技术特点

- MQTT 消息通信
- UDP 音频传输
- AES-CTR 加密
- Opus 音频编解码

## 运行环境要求

- Python 3.12+
- Windows 系统
- 麦克风和扬声器设备
- 网络连接

## 安装步骤

1. 克隆项目：

```bash
git clone https://github.com/QiKeO/py-xiaozhi.git
cd py-xiaozhi
```

2. 安装依赖：

```bash
pip install -r requirements.txt
```

3. 安装 opus.dll：

- 将 opus.dll 复制到 C:\Windows\System32 目录下

## 使用方法

1. 启动程序：

```bash
python py-xiaozhi.py
```

2. 首次使用：

- 程序会提供验证码
- 访问控制台：https://xiaozhi.me/console/devices
- 输入验证码完成设备添加
- 重启程序即可使用

3. 操作说明：

- 按住空格键 🎤 - 开始说话
- 松开空格键 💭 - 等待回复
- ESC 键 ❌ - 退出程序

## 界面说明

程序使用彩色文字和图标提示当前状态：

- 🟢 绿色文字 - 用户输入
- 🔵 蓝色文字 - AI 回复
- ⚫ 灰色文字 - 系统状态
- 🔴 红色文字 - 错误提示

状态图标：

- 🎤 正在录音
- 💭 正在思考
- ▶️ 正在播放
- ⏸️ 播放暂停
- ✓ 已识别
- 🤖 AI 回复

## 常见问题

1. 启动报错：

   - 检查是否已安装 opus.dll
   - 确认麦克风和扬声器是否正常工作
   - 检查网络连接是否正常

2. 无法连接服务器：

   - 检查网络连接
   - 确认设备是否已在控制台添加
   - 重启程序重试

3. 音频问题：
   - 检查系统音量设置
   - 确认麦克风权限已开启
   - 检查音频设备是否被其他程序占用

## 注意事项

1. 首次运行需要联网
2. 确保麦克风权限已开启
3. 保持网络连接稳定
4. 按 ESC 键可安全退出

## 功能示例

1. 音乐播放：

```
用户：播放周杰伦的晴天
小智：好的，这是周杰伦的《晴天》
```

2. 智能对话：

```
用户：今天天气怎么样？
小智：让我看看...今天天气晴朗，气温适宜
```

## 依赖说明

主要依赖包：

- paho-mqtt >= 1.6.1 - MQTT 通信
- pyaudio >= 0.2.13 - 音频处理
- opuslib >= 3.0.1 - 音频编解码
- cryptography >= 41.0.0 - 加密功能
- pynput >= 1.7.6 - 键盘监听
- colorama >= 0.4.6 - 终端彩色显示
- requests >= 2.31.0 - HTTP 请求

## 开发说明

1. 代码结构：

- py-xiaozhi.py - 主程序
- requirements.txt - 依赖配置
- README.md - 使用文档

2. 通信协议：

- MQTT：消息传递
- UDP：音频传输

3. 安全机制：

- TLS 加密 MQTT 通信
- AES-CTR 加密音频数据
- 动态会话管理

## 更新日志

### v1.0.0

- ✨ 实现基础语音对话
- 🎨 添加彩色界面提示
- 🔒 加入数据加密传输
- 🎵 支持音乐播放功能
- 🔧 优化错误处理机制


## 当前实现（WebSocket 版）

以下内容描述当前实际运行的逻辑，取代上文 v1.0.0 中的 MQTT 方案。

### 架构变更

| 项目 | 旧版 v1.0.0 | 当前版本 |
|---|---|---|
| **控制消息** | MQTT over TLS，8883 端口 | WebSocket over TLS，443 端口 |
| **音频传输** | UDP，8884 端口 | WebSocket 二进制帧 |
| **音频加密** | 自行实现 AES-128-CTR | 依赖 WebSocket 的 TLS 通道 |
| **接入配置** | OTA 返回 mqtt 字段 | OTA 返回 websocket 字段 |

变更原因：官方服务器对这类设备已不再接受 MQTT 接入。实测 8883 端口 TCP 可连、TLS 握手成功，但发出 CONNECT 包后连接被立即断开，hello 永远收不到回复；同一服务器的 443 端口 /xiaozhi/v1/ 可正常完成 WebSocket 握手与 hello 交互。

### 运行流程

1. 读取或生成 device_config.json，其中保存 device_id 与 mac_addr
2. 向 https://api.tenclass.net/xiaozhi/ota/ 发起 POST，取响应中的 websocket.url 与 websocket.token
3. 建立 WebSocket 连接，请求头携带 Authorization: Bearer <token>、Protocol-Version: 1、Device-Id、Client-Id
4. 发送 hello，声明 version 3、transport websocket、format opus、上行采样率 16000、单声道、帧长 60ms
5. 服务端回 hello，从中读取 session_id 与下行采样率
6. 启动接收、播放、录音三个守护线程，进入按键对话

### 音频参数

| 方向 | 采样率 | 帧长 | 每帧样本数 | 编码 |
|---|---|---|---|---|
| **上行（麦克风）** | 16000 Hz | 60 ms | 960 | Opus |
| **下行（扬声器）** | 24000 Hz，以 hello 下发为准 | 60 ms | 1440 | Opus |

### 按键交互

- 按住空格：发送 listen、state=start、mode=manual，开始上行音频
- 松开空格：发送 listen、state=stop，等待识别与回复
- 播放过程中按空格：先发送 abort 并清空播放队列，再开始新一轮聆听
- 按 ESC：结束监听并关闭连接

### 运行环境与依赖

实测环境为 Python 3.10.11（64 位）。原有依赖基础上新增 websocket-client；paho-mqtt 与 cryptography 在 WebSocket 版本中已不再调用。

opus.dll 的查找顺序调整为：程序目录 → Python 安装目录 → C:\Windows\System32，命中后自动把所在目录加入 DLL 搜索路径，因此不必再强制复制到 System32。

### 启动方式（CMD）

```cmd
set PYTHONPATH=
set PYTHONHOME=
cd /d D:\xxx\py-xiaozhi
D:\Python310\python.exe py-xiaozhi.py
```

set 变量名= 的作用是清空该环境变量。企业微信客户端会向子进程注入 PYTHONPATH 与 PYTHONHOME，指向其自带的 3.10 库；不清空时会加载到错误的库文件，报 DLL load failed while importing _socket。

### 本次修复的问题

1. COLORS 字典原在第 52 行定义，而第 28 行的 check_opus_dll() 已在使用，opus.dll 不在 System32 时必然抛 NameError，已把定义前移
2. 原订阅主题由 subscribe_topic 拼接，而服务端该字段返回字符串 null，会订阅到 null/p2p/... 这类无效主题
3. MQTT 通道整体不可用，已改为 WebSocket 实现

### 待验证

hello 握手已实测通过，可正常拿到 session_id。语音识别环节在无真实麦克风输入的后台会话中未返回结果，需在实际桌面环境按住空格说话确认。

## 更新日志

### v1.1.0

- 🔄 通信层由 MQTT + UDP 改为 WebSocket over TLS
- 🎧 上行 16 kHz、下行 24 kHz 的 Opus 二进制帧传输
- 🛠 修复 COLORS 定义顺序导致的 NameError
- 🛠 移除无效的 MQTT 订阅主题拼接逻辑
- 📄 补充 CMD 启动时的环境变量清理说明