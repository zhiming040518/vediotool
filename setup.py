"""Setup script for videotool — works with or without pip (offline-safe)."""
from setuptools import __version__, setup, find_packages

# Setuptools before 61 ignores [project], so it needs explicit metadata.
legacy_metadata = {}
if int(__version__.split(".")[0]) < 61:
    legacy_metadata = dict(
        license="MIT",
        install_requires=[
            "opencv-python>=4.5",
            "numpy>=1.20",
            "prompt-toolkit>=3.0.20,<4",
        ],
    )

with open("README.md", encoding="utf-8") as f:
    long_description = f.read()

setup(
    name="videotool",
    version="1.0.0",
    description="A CLI tool to convert video files to image sequences",
    long_description=long_description,
    long_description_content_type="text/markdown",
    packages=find_packages(where="src"),
    package_dir={"": "src"},
    python_requires=">=3.8",
    **legacy_metadata,
    entry_points={
        "console_scripts": [
            "videotool=videotool.__main__:main",
        ],
    },
    classifiers=[
        "Development Status :: 4 - Beta",
        "Environment :: Console",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Topic :: Multimedia :: Video",
        "Topic :: Multimedia :: Video :: Conversion",
    ],
)
