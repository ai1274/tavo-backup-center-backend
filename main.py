"""Windows desktop entry. No backup data or tokens are served as static files."""
import ipaddress
import os
from pathlib import Path
import socket
import sqlite3
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import uvicorn

from server import create_app, valid_pin


HOME = Path(__file__).resolve().parent
BACKUPS = HOME / 'backups'


def local_addresses():
    hosts = ['127.0.0.1']
    for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
        if ip not in hosts and ipaddress.ip_address(ip).is_private:
            hosts.append(ip)
    return hosts


def launch():
    win = tk.Tk()
    win.title('Tavo 备份中心 · 后端')
    icon_path = HOME.parent / 'assets' / 'icon.png'
    if icon_path.is_file():
        icon = tk.PhotoImage(file=str(icon_path))
        win.iconphoto(True, icon)
    main = ttk.Frame(win, padding=20)
    main.grid(sticky='nsew')
    ip = tk.StringVar(value='127.0.0.1')
    port = tk.StringVar(value='8747')
    initial_pin = os.environ.get('BACKUP_TOKEN', '')
    password = tk.StringVar(value=initial_pin if valid_pin(initial_pin) else '')
    url = tk.StringVar()
    state = tk.StringVar(value='已停止 · 手机连接请选择电脑的局域网 IPv4')
    if initial_pin and not valid_pin(initial_pin):
        state.set('BACKUP_TOKEN 格式无效，请重新输入 4 位数字口令。')
    server = worker = None
    closing = False

    def field(label, widget):
        row = main.grid_size()[1]
        ttk.Label(main, text=label).grid(row=row, column=0, sticky='w', pady=7, padx=(0, 14))
        widget.grid(row=row, column=1, sticky='ew', pady=7)
        return widget

    check_input = win.register(lambda value: valid_pin(value, editing=True))
    fields = [field('监听地址', ttk.Combobox(main, textvariable=ip, values=local_addresses(), state='readonly')),
              field('端口', ttk.Entry(main, textvariable=port)),
              field('4 位数字口令', ttk.Entry(main, textvariable=password, show='*', width=42,
                                           validate='key', validatecommand=(check_input, '%P')))]
    field('MCP 地址', ttk.Entry(main, textvariable=url, state='readonly'))
    field('备份位置', ttk.Button(main, text='打开 backend / backups', command=lambda: os.startfile(BACKUPS)))
    ttk.Label(main, textvariable=state, wraplength=410).grid(columnspan=2, sticky='w', pady=12)
    controls = ttk.Frame(main)
    controls.grid(columnspan=2, sticky='e')

    def monitor():
        if worker.is_alive():
            if server.started and not server.should_exit:
                state.set('运行中 · Tavo 的 Authorization 请求头填 Bearer、一个空格和 4 位数字口令。')
                url.set(origin + '/mcp')
            win.after(400, monitor)
        elif closing:
            win.destroy()
        else:
            url.set('')
            state.set('服务已停止' if server.started else '启动失败，请检查端口、证书和本机 IP。')
            start.configure(state='normal')
            stop.configure(state='disabled')
            for widget in fields:
                widget.configure(state='readonly' if widget is fields[0] else 'normal')

    origin = ''

    def run():
        nonlocal server, worker, origin
        if not valid_pin(password.get()):
            messagebox.showerror('无法启动', '请输入 4 位数字口令（0–9）。')
            fields[2].focus_set()
            return
        try:
            host = ip.get()
            number = int(port.get())
            if not 1 <= number <= 65535:
                raise ValueError
            cert, key = HOME / 'cert.pem', HOME / 'key.pem'
            tls = {}
            if cert.exists() or key.exists():
                if not cert.is_file() or not key.is_file():
                    raise ValueError
                tls = dict(ssl_certfile=str(cert), ssl_keyfile=str(key))
            elif host != '127.0.0.1' and not messagebox.askyesno('仅限可信局域网',
                    '没有配置 TLS，口令和备份将通过明文 HTTP 传输。仅使用隔离可信网络，勿传含密钥的文件。继续吗？'):
                return
            origin = f'{"https" if tls else "http"}://{host}:{number}'
            app = create_app(BACKUPS, origin, password.get())
            server = uvicorn.Server(uvicorn.Config(app, host=host, port=number, access_log=False,
                                                  proxy_headers=False, log_level='warning', **tls))
        except (ValueError, OSError, sqlite3.Error):
            messagebox.showerror('无法启动', '请检查端口、证书及备份目录。')
            return
        for widget in [start, *fields]:
            widget.configure(state='disabled')
        stop.configure(state='normal')
        state.set('正在启动…')
        worker = threading.Thread(target=server.run)
        worker.start()
        monitor()

    def shutdown(exit_window=False):
        nonlocal closing
        if worker and worker.is_alive():
            closing = exit_window
            state.set('等待正在进行的传输结束…')
            server.should_exit = True
        elif exit_window:
            win.destroy()

    start = ttk.Button(controls, text='启动服务', command=run)
    start.pack(side='left', padx=6)
    stop = ttk.Button(controls, text='停止服务', command=shutdown, state='disabled')
    stop.pack(side='left')
    win.protocol('WM_DELETE_WINDOW', lambda: shutdown(True))
    BACKUPS.mkdir(exist_ok=True)
    win.mainloop()


if __name__ == '__main__':
    launch()
