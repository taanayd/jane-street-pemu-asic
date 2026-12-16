# Draw record

* Rules commit: `79a6c57eabde3adf485e1b4feab6b6a91a51bdb3` (2026-12-02T05:00:43Z), which
  fixes the pool (`POOL.txt`, sha256 `6ad6dc5f…52ea8`) and the time T = 2026-12-02T05:30:00Z.
* Hardware: tag `hw-v0.3-freeze` = `11ee76143b295ceba8c8c8026317d8140cb5d7ca`.
* Public randomness: the first `llvm/llvm-project` `main` commit (first-parent order) with
  committer date ≥ T:

  `H = 28d380bdb16b0a16fef4a0db0b82139075c7df9a`
  (Ian Anderson, committer date 2026-12-01T21:36:51-08:00 = 05:36:51Z,
  "[Modules][ObjC] Objective-C protocols aren't visible in local submodule visibility (#247826)").
  The commit before it in first-parent order, `df9a3f20…`, was committed at 05:14:26Z.

* `python3 trial/draw.py 28d380bdb16b0a16fef4a0db0b82139075c7df9a` gives:

  1. HD44780 character LCD, 4-bit parallel write
  2. LIN 2.x master frame (break, sync, protected ID, data, enhanced checksum)
  3. Biphase-mark (S/PDIF-style) encoder
  4. Quadrature encoder position counter

Results are in `trial/RESULTS.md`.
