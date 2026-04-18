import subprocess
import os
import sys
import threading
import time
from typing import Callable

import requests

class NgrokManager:
    def __init__(self, port: int, url_callback: Callable[[str], None], log_callback: Callable[[str, str], None]):
        self.port = port
        self.url_cb = url_callback
        self.log = log_callback
        self.authtoken = ""
        self._process = None
        self._worker_thread = None
        self._stop_event = threading.Event()
        self._public_url = ""

    def _get_ngrok_path(self):
        # Handle PyInstaller temporary folder
        if hasattr(sys, '_MEIPASS'):
            base_path = sys._MEIPASS
        else:
            base_path = os.path.dirname(os.path.abspath(__file__))
            
        ngrok_exe = os.path.join(base_path, "ngrok.exe")
        if not os.path.exists(ngrok_exe):
            self.log('ERROR', f"ngrok.exe not found at {ngrok_exe}!")
            return None
        return ngrok_exe

    def _select_public_url(self, tunnels):
        preferred = []
        fallback = []
        for tunnel in tunnels:
            if tunnel.get("proto") != "https":
                continue
            public_url = str(tunnel.get("public_url") or "").strip()
            if not public_url:
                continue
            fallback.append(public_url)
            addr = str(tunnel.get("config", {}).get("addr") or "")
            if str(self.port) in addr:
                preferred.append(public_url)
        if preferred:
            return preferred[0]
        return fallback[0] if fallback else ""

    def start(self):
        if self._process is not None:
            self.stop()
        ngrok_path = self._get_ngrok_path()
        if not ngrok_path:
            self.url_cb("")
            return

        self.log('INFO', f"Starting ngrok on port {self.port}...")
        self._public_url = ""
        self.url_cb("")
        try:
            cmd = [ngrok_path, "http", str(self.port)]
            if self.authtoken:
                cmd.extend(["--authtoken", self.authtoken])
                
            # CREATE_NO_WINDOW = 0x08000000 to hide console
            self._process = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000
            )
        except Exception as e:
            self.log('ERROR', f"Failed to start ngrok process: {e}")
            self.url_cb("")
            return

        self._stop_event.clear()
        self._worker_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._worker_thread.start()

    def stop(self):
        self._stop_event.set()
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._process.kill()
            self._process = None
        if self._worker_thread is not None:
            self._worker_thread.join(timeout=2)
            self._worker_thread = None
        self._public_url = ""
        self.url_cb("")
        self.log('INFO', "ngrok process stopped.")

    def _monitor_loop(self):
        # Poll for ngrok public API
        api_url = "http://127.0.0.1:4040/api/tunnels"
        max_attempts = 30
        attempts = 0
        
        while not self._stop_event.is_set() and attempts < max_attempts:
            try:
                response = requests.get(api_url, timeout=2)
                if response.status_code == 200:
                    data = response.json()
                    public_url = self._select_public_url(data.get("tunnels", []))
                    if public_url:
                        self._public_url = public_url
                        self.url_cb(self._public_url)
                        self.log('SUCCESS', f"ngrok tunnel established: {self._public_url}")
                        return
            except requests.exceptions.RequestException:
                pass
                
            time.sleep(1)
            attempts += 1
            
        if not self._public_url and not self._stop_event.is_set():
            self.log('ERROR', "Failed to retrieve ngrok public URL after 30 seconds.")
            self.url_cb("")
