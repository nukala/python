from datetime import datetime
import os
from PIL import Image
from PIL.ExifTags import TAGS
import sys

# /// script
# dependencies = [
#    "pillow",
#    "typer",
# ]
# ///

def get_image_info(image_path):
    # Check if file exists
    if not os.path.exists(image_path):
        return f"Error: File '{image_path}' not found."

    # 1. Gather OS File System Information
    file_stats = os.stat(image_path)
    file_size_kb = file_stats.st_size / 1024
    creation_time = datetime.fromtimestamp(file_stats.st_ctime).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    modification_time = datetime.fromtimestamp(file_stats.st_mtime).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    info = {
        "File Name": os.path.basename(image_path),
        "File Path": os.path.abspath(image_path),
        "File Size (KB)": round(file_size_kb, 2),
        "Created / Added": creation_time,
        "Last Modified": modification_time,
    }

    # 2. Gather Basic Image Properties
    try:
        with Image.open(image_path) as img:
            info["Format"] = img.format
            info["Width (px)"] = img.width
            info["Height (px)"] = img.height
            info["Mode (Color Space)"] = img.mode

            # 3. Extract EXIF Metadata (Camera/GPS data if available)
            exif_data = img.getexif()
            if exif_data:
                info["EXIF Data"] = {}
                for tag_id, value in exif_data.items():
                    # Translate numerical tag IDs to human-readable names
                    tag_name = TAGS.get(tag_id, tag_id)
                    # Keep values clean and readable
                    if isinstance(value, bytes):
                        value = value.decode(errors="replace")
                    info["EXIF Data"][tag_name] = value
            else:
                info["EXIF Data"] = "No EXIF metadata found."

    except Exception as e:
        info["Image Error"] = f"Could not parse image properties: {e}"

    return info


# --- Execution Example ---
if __name__ == "__main__":
    # Replace with your actual image file path
    target_image = sys.argv[1]

    image_details = get_image_info(target_image)

    # Print out gathered information
    if isinstance(image_details, dict):
        for key, val in image_details.items():
            if key == "EXIF Data" and isinstance(val, dict):
                print("\n--- EXIF Metadata ---")
                for exif_key, exif_val in val.items():
                    print(f"  {exif_key}: {exif_val}")
            else:
                print(f"{key}: {val}")
    else:
        print(image_details)
