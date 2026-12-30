---
name: perf-analysis
description: "Measure speed or memory so that the number can be trusted. Use before you claim that something is faster, slower, or smaller, or when the speed gate fails."
---

# Performance analysis

1. **Name the user's cost**: which command, how often it runs, and what limit matters. Work that saves 2 ms on a yearly job is noise.
2. **Count before you time.** Instructions, system calls, files opened, imports, and peak memory hardly vary. Wall time does.
   `python3 -X importtime`, `/usr/bin/time -v`, and `strace -c` find most causes in a small script.
3. **Interleave the runs: ABBA.** Old, new, new, old, and repeat. Never all of the old and then all of the new: heat, caches, and
   other work drift between the two blocks. `python3 scripts/bench-abba.py --base origin/main` does it.
4. **Run A against A first.** The difference you see is your noise. A change smaller than that is no result.
5. **Explain the number.** Name the cause and predict what removing it does. Remove it and see. A speedup with no cause is not found
   yet.
6. **Report** old, new, ratio, number of runs, noise, machine load, and what got worse. A faster run that uses more memory is a trade,
   not a win.

- Check that both sides did the same work: compare the output, not just the clock.
- Never raise a limit to pass the gate. Find the cause, or show the user the trade.
