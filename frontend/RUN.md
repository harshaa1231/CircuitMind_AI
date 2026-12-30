# Run CircuitMind (web)

**Needs:** Node.js 22 and npm. For Live mode, the backend repo this folder sits in (its `.venv` and `.env`).

## Cached demo (works offline)

```bash
cd web
npm install
npm run build && npm run start      # http://localhost:3000
```

1. Switch the top-right toggle to **Cached**.
2. Under the schematic drop zone, click **Board A**, then pick the prompt **1 kHz sine on WAVE_OUT**.
3. Press **Generate and verify** (Ctrl/⌘+Enter). The netlist, plan and code come from the committed demo cache; the HEX is simulated and verified again in your browser: **Verified**.
4. Hover a register such as `TCCR1B` for its datasheet quote and page.
5. Use the expand buttons on the code and scope headers (they split the right column 50/50 by default).
6. Click **Board B** and run: the two schematic reads disagree on two pins. Pick **PWM_OUT** and **GND**; the run restarts and verifies, and the board-swap diff appears under the schematic.
7. Try **Board C** (identity mismatch), **Board E** (NE555, nothing to program), and the UNO's **1 kHz sine on D9** (the planner asks; choose option b).

## Live (the real backend)

```bash
cd ..                                   # repo root
scripts/dev_stack.sh                    # API :8000 (.env), build service :8001 (BUILD_SIG_KEY only)
cd frontend/web
printf 'NEXT_PUBLIC_CIRCUITMIND_API=http://localhost:8000\nNEXT_PUBLIC_CIRCUITMIND_BUILD=http://localhost:8001\n' > .env.local
npm run build && npm run start
```

Live is the default when the API is configured. Any prompt is planned by the API; new schematics need the demo key and the consent box.

## Checks

```bash
cd web
npm run typecheck && npm run lint && npm test
npx playwright install chromium   # once
npm run build && npx playwright test --trace off
node scripts/sweep.mjs http://localhost:3000 live    # every cached prompt, fresh simulations
```
