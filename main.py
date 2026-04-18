import sys
import os
import io
import ctypes
import tempfile
import traceback
import logging

def app_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

APP_DIR = app_base_dir()

# Configure logging to file immediately
logging.basicConfig(
    filename=os.path.join(APP_DIR, 'app.log'),
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

def startup_error(msg, detail=None):
    logging.error(f"{msg}\n{detail if detail else ''}")
    # Try to show a GUI message box if QApplication exists, otherwise print
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        if not QApplication.instance():
            _temp_app = QApplication(sys.argv)
        msg_box = QMessageBox()
        msg_box.setIcon(QMessageBox.Icon.Critical)
        msg_box.setText(msg)
        if detail:
            msg_box.setInformativeText(detail)
        msg_box.setWindowTitle("Startup Error")
        msg_box.exec()
    except Exception:
        print(f"CRITICAL ERROR: {msg}\n{detail}")

try:
    from PySide6.QtCore import QLockFile, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    from gui import MainWindow, UIBridge
    from mt5_manager import MT5Manager
    from ngrok_manager import NgrokManager
    import server
except Exception:
    startup_error("Failed to load application modules.", traceback.format_exc())
    sys.exit(1)

def main():
    logging.info("Application starting...")
    try:
        app = QApplication(sys.argv)
        
        # Set AppUserModelID for taskbar grouping
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('tradingbridge.v1.0')
        except Exception:
            pass

        # Single Instance Lock
        lock_path = os.path.join(tempfile.gettempdir(), "tradingbridge_v1.lock")
        lock_file = QLockFile(lock_path)
        if not lock_file.tryLock(200):
            lock_info = lock_file.getLockInfo()
            if lock_file.removeStaleLockFile() and lock_file.tryLock(200):
                logging.warning(f"Recovered stale lock file: {lock_info}")
            else:
                logging.warning(f"Another instance is already running: {lock_info}")
                msg = QMessageBox()
                msg.setIcon(QMessageBox.Icon.Warning)
                msg.setText("TradingBridge is already running.")
                msg.setInformativeText("Please check your system tray or Task Manager.\nOnly one instance can run at a time.")
                msg.setWindowTitle("Already Running")
                msg.exec()
                sys.exit(1)
        
        bridge = UIBridge()
        
        def ui_log_cb(level: str, msg: str):
            logging.info(f"[{level}] {msg}")
            bridge.log_signal.emit(level, msg)
            
        def url_cb(url: str):
            bridge.url_signal.emit(url)
            
        def mt5_status_cb(is_connected: bool):
            bridge.mt5_status_signal.emit(is_connected)

        mt5_mgr = MT5Manager(log_callback=ui_log_cb, status_callback=mt5_status_cb)
        ngrok_mgr = NgrokManager(port=8000, url_callback=url_cb, log_callback=mt5_mgr.log)
        window = MainWindow(bridge, mt5_mgr, ngrok_mgr, None)
        window.showMaximized()
        window.raise_()
        window.activateWindow()
        app.processEvents()

        def start_background_services():
            try:
                srv = server.start_server(host="127.0.0.1", port=8000, mt5_mgr=mt5_mgr, log_cb=mt5_mgr.log)
                window.server_inst = srv
                ngrok_mgr.start()
            except Exception:
                startup_error("Failed to start background services.", traceback.format_exc())
                app.quit()

        QTimer.singleShot(0, start_background_services)

        exit_code = app.exec()
        logging.info(f"Application exiting with code {exit_code}")
        return exit_code
        
    except Exception:
        startup_error("An unexpected error occurred during startup.", traceback.format_exc())
        return 1
    finally:
        if 'lock_file' in locals():
            lock_file.unlock()

if __name__ == "__main__":
    main()
