import urllib.request
import zipfile
import os

NGROK_URL = "https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-windows-amd64.zip"
ZIP_PATH = "ngrok.zip"
TARGET_EXE = "ngrok.exe"

def download_ngrok():
    if os.path.exists(TARGET_EXE):
        print("ngrok.exe already exists. Skipping download.")
        return

    print("Downloading ngrok for Windows amd64...")
    try:
        urllib.request.urlretrieve(NGROK_URL, ZIP_PATH)
        print("Download complete. Extracting...")
        
        with zipfile.ZipFile(ZIP_PATH, 'r') as zip_ref:
            zip_ref.extractall(".")
            
        print("Extraction complete.")
    except Exception as e:
        print(f"Error downloading or extracting ngrok: {e}")
    finally:
        if os.path.exists(ZIP_PATH):
            os.remove(ZIP_PATH)
            print("Cleaned up zip file.")

if __name__ == "__main__":
    download_ngrok()
