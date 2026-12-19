# Whisper.cpp ARM64 Cross-Compile Recipe

**Goal:** Produce a working `whisper-cli` binary for ARM64 (aarch64) so audio STT works on SDM439-class devices without requiring users to compile from source.

**Whisper.cpp releases are source-only** — the latest release (v1.9.6) has `"assets": []`, no prebuilt binaries. There is no `whisper-cli-arm64` binary available anywhere. On your dev machine, `whisper-cli` is a Python shim (`tests/tools/whisper-cli-shim.py`) that reads sidecar `.txt` files — **no real transcription occurs**. On SDM439 (ARM64), audio STT cannot work without a real `whisper-cli` binary compiled for ARM64.

---

## Path A — Cross-Compile from x86 Dev (Recommended)

This produces a prebuilt ARM64 binary you can ship in your release. No build tools needed on the target device.

### Prerequisites (on dev machine)

```bash
sudo apt install gcc-aarch64-linux-gnu g++-aarch64-linux-gnu cmake
```

### Cross-Compile

whisper.cpp does **not** ship an `arm64-linux-gnu.toolchain.cmake` file in its `cmake/` directory. Use cmake's direct cross-compile flags instead:

```bash
git clone https://github.com/ggml-org/whisper.cpp
cd whisper.cpp
git checkout v1.9.6  # or latest stable

mkdir build-arm64 && cd build-arm64
cmake .. \
  -DCMAKE_SYSTEM_NAME=Linux \
  -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
  -DCMAKE_C_COMPILER=aarch64-linux-gnu-gcc \
  -DCMAKE_CXX_COMPILER=aarch64-linux-gnu-g++ \
  -DCMAKE_BUILD_TYPE=Release \
  -DWHISPER_BUILD_TESTS=OFF \
  -DGGML_STATIC=ON \
  -DWHISPER_COREML=OFF \
  -DWHISPER_METAL=OFF \
  -DWHISPER_CUDA=OFF \
  -DWHISPER_OPENCL=OFF \
  -DWHISPER_SYCL=OFF \
  -DWHISPER_VULKAN=OFF \
make whisper-cli -j$(nproc)
```

Some cmake flags (`-DWHISPER_MPI=OFF`, `-DWHISPER_RPC=OFF`, `-DWHISPER_HTTP=OFF`) are not recognized by whisper.cpp's CMakeLists — cmake warns but ignores them. They're omitted here.

### Verify (on x86 dev machine)

```bash
file bin/whisper-cli
# Expected: ELF 64-bit LSB pie executable, aarch64, version 1 (SYSV)

readelf -h bin/whisper-cli | grep Machine
# Expected: Machine:                              AArch64
```

**Do NOT use `ldd`** — it tries to load the binary as x86_64 and fails. `file` and `readelf -h` read the ELF header directly and work correctly.

### Ship

Copy `bin/whisper-cli` to your release artifacts. On SDM439:
```bash
sudo cp whisper-cli /usr/local/bin/whisper-cli
sudo chmod +x /usr/local/bin/whisper-cli
```

---

## Path B — Compile on ARM64 Device (Fallback)

If cross-compilation fails (toolchain issues, missing headers, etc.), compile directly on the target:

```bash
# On SDM439 (Debian ARM64)
sudo apt install -y build-essential cmake
git clone https://github.com/ggml-org/whisper.cpp
cd whisper.cpp && git checkout v1.9.6
mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF -DGGML_STATIC=ON
make whisper-cli -j$(nproc)
sudo cp bin/whisper-cli /usr/local/bin/
sudo chmod +x /usr/local/bin/whisper-cli
```

**Verify:**
```bash
whisper-cli --help
# Should show usage, not "command not found" or architecture mismatch
```

---

## CI for "Eternally Optimized"

To keep the ARM64 binary current with whisper.cpp releases, add a GitHub Actions workflow that runs in **your own repo** (not whisper.cpp's) — you cannot upload to whisper.cpp's release page:

```yaml
# .github/workflows/build-whisper-arm64.yml
name: Build whisper.cpp ARM64
on:
  workflow_dispatch:  # manual trigger
  schedule:
    - cron: "0 0 * * 1"  # weekly check for new whisper.cpp

jobs:
  build-arm64:
    runs-on: ubuntu-latest
    steps:
      - name: Download latest whisper.cpp source
        run: |
          git clone --depth 1 https://github.com/ggml-org/whisper.cpp
      - name: Install cross-compiler
        run: sudo apt-get install -y gcc-aarch64-linux-gnu g++-aarch64-linux-gnu cmake
      - name: Build whisper-cli ARM64
        run: |
          cd whisper.cpp
          mkdir build && cd build
          cmake .. -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
                   -DCMAKE_C_COMPILER=aarch64-linux-gnu-gcc \
                   -DCMAKE_CXX_COMPILER=aarch64-linux-gnu-g++ \
                   -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF -DGGML_STATIC=ON
          make whisper-cli
      - name: Upload to YOUR release
        run: |
          gh release upload whisper-cli-mirror ./whisper.cpp/build/bin/whisper-cli --clobber
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

**Important:** This workflow runs in **your** repository, not whisper.cpp's. It downloads whisper.cpp source, compiles ARM64, and uploads the binary to **your own release** page (`whisper-cli-mirror`). You control the artifact; whisper.cpp's release page is read-only.

This runs weekly — new whisper.cpp release triggers a new ARM64 binary — satisfying the "eternally optimized" requirement that fallback models stay current.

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

---

## Path C — Android/Termux (No `apt`, No `systemctl`)

If your SDM439 target runs Android with Termux (not Debian ARM64), the install path is different:

- **Package manager:** `pkg install` instead of `apt`
- **No `sudo`:** Termux runs as your user; no root
- **No systemd:** Use `termux-services` (runit) or `nohup` for background services
- **Whisper ARM64 binary:** Cross-compile on x86 dev, push via `adb push` or `scp` to `$PREFIX/bin/`
- **Ollama:** Use Termux package or download ARM64 binary from ollama.com directly

See `docs/INSTALL_SDM439.md` for both paths. This doc covers both Debian ARM64 and Android Termux paths.
