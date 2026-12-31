Open Personal Agent（常用名 Open-Pagent，简称 OPA）
Windows 免安装 EXE 版
======================================

使用方法：
1. 把整个 OPA-Windows 文件夹解压到任意目录（不要只复制 OPA.exe）。
2. 双击 OPA.exe 启动。Open-Pagent 会在本机启动服务，并自动用 Edge/Chrome 打开独立应用窗口。
   （OPA.bat 是备用启动脚本；调试时用 OPA-debug.bat。）
3. 第一次打开时在「设置 → 模型服务」里连接模型（本机 Ollama 或在线 API）。
4. 手机远程：在「设置 → 远程邮箱」连接任意支持 IMAP/SMTP 的邮箱（163、QQ、139、Gmail 等），手机给该邮箱发主题以 OPA 开头的邮件即可。首次启动会先问你是否绑定云电脑，也可以先用本机模式。
5. 用完后可以双击 Close-OPA.bat 关闭后台服务；调试时用 OPA-debug.bat 可以看到日志。

说明：
- 这是免安装便携版，不需要额外安装 Python。
- OPA 的数据保存在 %APPDATA%\OPAA。
- 云服务器连接使用 Windows 自带的 OpenSSH 客户端（Win10/11 一般自带 ssh.exe）。
- 本版本由 macOS 交叉组装，未在真实 Windows 机器上启动测试；如打不开请先运行 OPA-debug.bat 把报错窗口内容发给开发者。
