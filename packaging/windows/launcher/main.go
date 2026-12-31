//go:build windows

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

var (
	user32       = syscall.NewLazyDLL("user32.dll")
	messageBoxW  = user32.NewProc("MessageBoxW")
)

func messageBox(text string) {
	title, _ := syscall.UTF16PtrFromString("OPA")
	body, _ := syscall.UTF16PtrFromString(text)
	messageBoxW.Call(0, uintptr(unsafe.Pointer(body)), uintptr(unsafe.Pointer(title)), 0x10)
}

func main() {
	exePath, err := os.Executable()
	if err != nil {
		messageBox("无法确定 OPA.exe 所在目录，请重新解压 OPA-Windows 压缩包。")
		return
	}
	dir := filepath.Dir(exePath)
	pythonw := filepath.Join(dir, "python", "pythonw.exe")
	script := filepath.Join(dir, "app", "opa_launcher.py")
	if _, err := os.Stat(pythonw); err != nil {
		messageBox("找不到 python\\pythonw.exe。\n请把整个 OPA-Windows 压缩包完整解压后再双击 OPA.exe，不要只复制 OPA.exe。")
		return
	}
	if _, err := os.Stat(script); err != nil {
		messageBox("找不到 app\\opa_launcher.py。\n请重新解压完整的 OPA-Windows 压缩包。")
		return
	}
	cmd := exec.Command(pythonw, script)
	cmd.Dir = dir
	cmd.SysProcAttr = &syscall.SysProcAttr{
		HideWindow:    true,
		CreationFlags: 0x00000008, // DETACHED_PROCESS
	}
	if err := cmd.Start(); err != nil {
		messageBox("启动 OPA 失败：" + err.Error() + "\n请尝试运行 OPA-debug.bat 查看详细报错。")
		return
	}
	_ = cmd.Process.Release()
}
