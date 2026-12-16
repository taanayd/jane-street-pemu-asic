# Flexibility trial: protocols drawn after the hardware freeze

The competition's main judging criterion is whether the chip can be reprogrammed for
protocols it was not designed for. This trial tests exactly that, under rules fixed in
advance.

## Rules (committed before the draw)

1. **The hardware is frozen** at git tag `hw-v0.3-freeze`
   (commit `11ee76143b295ceba8c8c8026317d8140cb5d7ca`). Nothing under `src/` may change
   for any trial protocol. Only new files in `firmware/` and `test/` are allowed.
2. **The candidate pool** is the 16 protocols in `trial/POOL.txt`, one per line, in that
   order. None of them has firmware in this repo at the freeze, and none motivated an ISA
   feature. The hardware additions in v0.3 were made for CAN arbitration, 1-Wire timeouts and
   UART parity, so those protocols are **not** in the pool.
3. **The draw uses public randomness that did not exist when these rules were written:**
   the hash of the first commit on `llvm/llvm-project` branch `main`, in first-parent order,
   whose committer date is at or after **2026-12-02T05:30:00Z**. Call it `H` (40 hex
   characters).
4. **Drawing 4 protocols:** start from the full pool list. For k = 0, 1, 2, 3:
   `d = int(sha256(H + ":" + str(k)).hexdigest(), 16) mod len(remaining)`. Take the d-th
   item (counting from 0) of the remaining list and remove it from the list.
   `trial/draw.py` does exactly this.
5. **Pass criterion for each drawn protocol:**
   * It is implemented as firmware for the frozen hardware.
   * A cocotb test drives the real chip top through the SPI host port.
   * The waveform is checked by an independent Python model of the far-end device, and
     by a sigrok protocol decoder where one exists.
   * It passes on RTL and on the gate-level netlist.
6. **Every drawn protocol is reported, pass or fail.** A failure is written up with its
   cause (missing ISA feature, IMEM size, timing) and is never replaced by another draw.

## Honest limitation

Until this repository is public, the order "rules committed, then randomness published"
rests on this repo's own commit history, which its author controls. The LLVM commit `H`
is public and timestamped by its authors, so the draw itself can be reproduced exactly by
anyone. What cannot be proven from here is that this file was not written after `H` was
known. Pushing the repository, with this commit history, is what makes the ordering
checkable.
