from PIL import Image, ImageDraw

def create_icon():
    # Create a 256x256 image with transparent background
    size = 256
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Draw a "Bridge" shape using deep blue and cyan
    # Main arch
    draw.chord([20, 100, 236, 220], 180, 0, fill="#1a2a6c")
    draw.rectangle([20, 160, 236, 180], fill="#1a2a6c")
    
    # Candlestick bars on top of the bridge
    # Green bar
    draw.rectangle([80, 40, 100, 100], fill="#4CAF50")
    draw.line([90, 20, 90, 120], fill="#4CAF50", width=4)
    
    # Red bar
    draw.rectangle([150, 60, 170, 130], fill="#F44336")
    draw.line([160, 40, 160, 150], fill="#F44336", width=4)

    # Save as ICO
    img.save('icon.ico', format='ICO', sizes=[(16,16), (32,32), (48,48), (64,64), (128,128), (256,256)])
    print("icon.ico created successfully!")

if __name__ == "__main__":
    create_icon()
