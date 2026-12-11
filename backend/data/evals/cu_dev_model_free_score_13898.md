# Job 33 · Model-free CU development score

I verified the SHA-256 from Job 31 and graded its saved predictions against the references rebuilt from Job 22 at 71c08998e4. The repaired coverage and structural counts matched Job 22's receipt. Two offline scoring runs produced byte-identical results from the same 200 development markets.

| Field | Cases with a reference | Right | Wrong | Share right |
| --- | ---: | ---: | ---: | ---: |
| junk_flags | 200 | 199 | 1 | 99.5% |
| liveness | 0 | 0 | 0 | n/a |
| event_date | 21 | 21 | 0 | 100% |
| geography | 20 | 20 | 0 | 100% |
| stakes | 7 | 7 | 0 | 100% |
| breadth | 7 | 7 | 0 | 100% |

Wrong case **62178322**, junk_flags. Prediction **["ladder"]**, reference **[]**. The repaired reference keeps opposite cut directions apart.

Job 22's 46 liveness references use the November 25 pilot input, while Job 31 predicts from the November 27 development snapshot. The matched-time rule leaves zero comparable liveness references. The four event and district fields use the same rules in the writer and reference, so their scores check reproduction. The junk flag result covers the structural ladder and date-bucket flags.

- Job 31 prediction file SHA-256 **8f0cf2e63de9f9abd977c6b74c3d76379d44750bdec008e9c3023d948e9b1726**
- Job 22 receipt SHA-256 **fdbe0406cec54b84a5d6361e395226e76f09849c360d5e5ab05915ca2b8f38cc**
- Development snapshot SHA-256 **31495cc0e36de1705bc8bc093336f67db794fb29a5e35322d9abc426a56cec6b**
- Score receipt SHA-256 **2f18f8a290e84788c1e73f40017255a7bac9969b5fcbd2c4e5c09a5bcbb39f7a**

Five startup tests passed. Both score runs used a guard that blocks network and sealed-file access.
