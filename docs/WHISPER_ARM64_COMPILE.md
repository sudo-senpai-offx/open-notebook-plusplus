# Whisper.cpp ARM64 Cross-Compile Recipe

**Goal:** Produce a working `whisper-cli` binary for ARM64 (aarch64) so audio STT works on SDM439-class devices without requiring users to compile from source.

## Why This Is Needed

whisper.cpp releases are **source-only** — the latest release (v1.9.6) has `"assets": []`, no prebuilt binaries. There is no `whisper-cli-arm64` binary available anywhere.

On your dev machine, `whisper-cli` is a Python shim (`tests/tools/whisper-cli-shim.py`) that reads sidecar `.txt` files — **no real transcription occurs**. On SDM439 (ARM64), audio STT cannot work without a real `whisper-cli` binary compiled for ARM64.

---

## Path A — Cross-Compile from x86 Dev (Recommended)

This produces a prebuilt ARM64 binary you can ship in your release. No build tools needed on the target device.

### Prerequisites (on dev machine)

```bash
sudo apt install gcc-aarch64-linux-gnu g++-aarch64-linux-gnu
```

### Cross-Compile

```bash
git clone https://github.com/ggml-org/whisper.cpp
cd whisper.cpp
git checkout v1.9.6  # or latest stable

mkdir build-arm64 && cd build-arm64
cmake .. \
  -DCMAKE_TOOLCHAIN_FILE=../cmake/arm64-linux-gnu.toolchain.cmake \
  -DCMAKE_BUILD_TYPE=Release \
  -DWHISPER_BUILD_TESTS=OFF \
  -DGGML_STATIC=ON \
  -DWHISPER_COREML=OFF \
  -DWHISPER_METAL=OFF \
  -DWHISPER_CUDA=OFF \
  -DWHISPER_OPENCL=OFF \
  -DWHISPER_SYCL=OFF \
  -DWHISPER_VULKAN=OFF \
  -DWHISPER_MPI=OFF \
  -DWHISPER_RPC=OFF \
  -DWHISPER_HTTP=OFF \
make whisper-cli -j$(nproc)
```

### Verify

```bash
file bin/whisper-cli
# Expected: ELF 64-bit LSB pie executable, aarch64, version 1 (SYSV), dynamically linked, interpreter /lib64/ld-linux-aarch64.so.1

ldd bin/whisper-cli
# Should show ARM64 libraries, not x86_64
```

### Ship

Copy `bin/whisper-cli` to your release artifacts. On SDM439:
```bash
sudo cp whisper-cli /usr/local/bin/
sudo chmod +x /usr/local/bin/whisper-cli
```

---

## Path B — Compile on ARM64 Device (Fallback)

If cross-compilation fails (toolchain issues, missing headers, etc.), compile directly on the target:

```bash
# On SDM439
sudo apt install -y build-essential cmake
git clone https://github.com/ggml-org/whisper.cpp
cd whisper.cpp && git checkout v1.9.6
mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF -DGGML_STATIC=ON
make whisper-cli -j$(nproc)
sudo cp bin/whisper-cli /usr/local/bin/
sudo chmod +x /usr/local/bin/whisper-cli
```

### Verify

```bash
whisper-cli --help
# Should show usage, not "command not found" or architecture mismatch
```

---

## CI for "Eternally Optimized"

To keep the ARM64 binary current with whisper.cpp releases, add a GitHub Actions workflow:

```yaml
# .github/workflows/build-whisper-arm64.yml
name: Build whisper.cpp ARM64
on:
  release:
    types: [published]
jobs:
  build-arm64:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          repository: ggml-org/whisper.cpp
          ref: ${{ github.event.release.tag_name }}
      - name: Install cross-compiler
        run: sudo apt-get install -y gcc-aarch64-linux-gnu g++-aarch64-linux-gnu
      - name: Build whisper-cli ARM64
        run: |
          mkdir build && cd build
          cmake .. -DCMAKE_TOOLCHAIN_FILE=../cmake/arm64-linux-gnu.toolchain.cmake -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF -DGGML_STATIC=ON
          make whisper-cli
      - name: Upload artifact
        uses: actions/upload-release-asset@v1
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        with:
          upload_url: ${{ github.event.release.upload_url }}
          asset_path: ./build/bin/whisper-cli
          asset_name: whisper-cli-aarch64
          asset_content_type: application/octet-stream
```

This ensures every whisper.cpp release triggers an ARM64 binary build — satisfying the "eternally optimized" requirement that fallback models stay current.

---

## Verification on SDM439

After installing `whisper-cli`:

```bash
# Basic smoke test
whisper-cli --help | head -5

# Model download (whisper-tiny Q5_1, ~32MB)
mkdir -p ~/.onpp/models
curl -L -o ~/.onpp/models/ggml-tiny-q5_1.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin

# Transcribe a test file
whisper-cli -m ~/.onpp/models/ggml-tiny-q5_1.bin -f test.wav -otxt
# Should produce test.txt with transcribed text
```
