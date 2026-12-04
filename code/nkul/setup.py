"""Installation de NKUL."""

from pathlib import Path
from setuptools import find_packages, setup

setup(
    name="nkul",
    version="2.0.0",
    description="Messagerie pair-à-pair décentralisée et chiffrée de bout en bout",
    long_description=Path("README.md").read_text(encoding="utf-8"),
    long_description_content_type="text/markdown",
    packages=find_packages(exclude=["tests", "tests.*"]),
    python_requires=">=3.10",
    install_requires=[
        "pynacl>=1.5.0",
        "cbor2>=5.4.0",
        "aiohttp>=3.9.0",
        "cryptography>=41.0.0",
        "argon2-cffi>=23.1.0",
    ],
    extras_require={
        "dht": ["kademlia>=2.2.2"],
        "calls": ["sounddevice>=0.4.6", "av>=12.0", "numpy>=1.24", "opencv-python-headless>=4.8"],
        "gui": ["PyQt5>=5.15.0", "qasync>=0.24.0", "pypdfium2>=4.0", "pyspellchecker>=0.8"],
        "media": ["Pillow>=10.0", "qrcode>=7.4", "pyzbar>=0.1.9",
                  "opencv-python-headless>=4.8"],
        "lora": ["meshtastic>=2.3"],                      # radio LoRa en USB (17.15)
        "tests": ["pytest>=7.0", "pytest-asyncio>=0.21", "pytest-cov>=4.0"],
    },
    entry_points={"console_scripts": ["nkul=gui:main",
                                  "nkul-console=console:main"]},
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3.10",
        "Topic :: Communications :: Chat",
        "Topic :: Security :: Cryptography",
    ],
)
