import { expect, test, type Page } from "@playwright/test";

// The document theme follows localStorage, and a fresh context has none, so the
// dark cases set it before the first paint.
async function boot(page: import("@playwright/test").Page, theme?: "dark") {
  if (theme) {
    await page.addInitScript((t) => localStorage.setItem("dftracer:theme", t), theme);
  }
  await page.goto("/");
  await expect(page.locator("nav.leftnav")).toBeVisible();
}

test("the shell boots with the run bar and the overview", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));

  await boot(page, "dark");

  // The runs bar: two finished runs plus the all-runs chip, no horizontal scroll.
  await expect(page.locator(".runs-bar")).toBeVisible();
  await expect(page.locator(".run-chip").first()).toBeVisible();
  const overflow = await page.evaluate(() => {
    const bar = document.querySelector(".runs-bar") as HTMLElement | null;
    return bar ? bar.scrollWidth - bar.clientWidth : -1;
  });
  expect(overflow).toBe(0);

  // Every overview card paints markup inside its own shadow root.
  await expect
    .poll(
      async () =>
        page.evaluate(
          () =>
            [...document.querySelectorAll('[id^="pcard-"]')].filter((slot) => {
              const root = (slot as HTMLElement).firstElementChild?.shadowRoot;
              return Boolean(root && root.textContent && root.textContent.trim().length > 20);
            }).length,
        ),
      { timeout: 60_000 },
    )
    .toBeGreaterThanOrEqual(10);

  expect(errors).toEqual([]);
});

test("a run chip scopes the view and a stale one is dropped", async ({ page }) => {
  await boot(page, "dark");
  const chip = page.locator(".run-chip").nth(1);
  const label = (await chip.textContent()) ?? "";
  await chip.click();
  await expect(page).toHaveURL(/[?&]run=/);
  await expect(page.locator(".run-chip.active, .run-chip.is-active").first()).toBeVisible({
    timeout: 30_000,
  });

  await page.goto("/?run=ghost_run_that_never_existed");
  await expect(page.locator("nav.leftnav")).toBeVisible();
  await expect(page).not.toHaveURL(/ghost_run_that_never_existed/);
  expect(label.length).toBeGreaterThan(0);
});

test("the timeline and the other views render without errors", async ({ page }) => {
  // A fetch the view supersedes while switching is aborted by the browser and
  // shows up as a console error; that is navigation noise, not a broken view.
  const noise = /Failed to fetch|ERR_ABORTED|net::ERR|AbortError/;
  const errors: string[] = [];
  page.on("console", (m) => m.type() === "error" && !noise.test(m.text()) && errors.push(m.text()));
  page.on("pageerror", (e) => !noise.test(String(e)) && errors.push(String(e)));

  await boot(page, "dark");
  await page.locator('nav.leftnav a[href*="view=timeline"]').first().click();
  await expect(page.locator("canvas").first()).toBeVisible({ timeout: 30_000 });

  for (const view of ["flamegraph", "sandwich", "provenance", "api"]) {
    await page.locator(`nav.leftnav a[href*="view=${view}"]`).first().click();
    await expect(page.locator("nav.leftnav")).toHaveClass(/leftnav/);
    await expect(page).toHaveURL(new RegExp(`view=${view}`));
  }
  // The list renders after the spec loads; asserting sooner misses its errors.
  await expect(page.locator(".api-ep").first()).toBeVisible();
  expect(errors).toEqual([]);
});

function cardTexts(page: import("@playwright/test").Page) {
  return page.evaluate(
    () =>
      Object.fromEntries(
        [...document.querySelectorAll('[id^="pcard-"]')].map((slot) => [
          (slot as HTMLElement).id,
          (slot as HTMLElement).firstElementChild?.shadowRoot?.textContent ?? "",
        ]),
      ) as Record<string, string>,
  );
}

const paintedCount = (texts: Record<string, string>) =>
  Object.values(texts).filter((t) => t.trim().length > 20).length;

test("the window filter reaches the cards and the label follows", async ({ page }) => {
  const embeds: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/panel/cards/embed")) embeds.push(decodeURIComponent(r.url()));
  });
  await boot(page, "dark");

  // The cards paint over the whole trace first, so the numbers a reader sees are
  // the full-trace ones until the window moves.
  await expect
    .poll(async () => paintedCount(await cardTexts(page)), { timeout: 60_000 })
    .toBeGreaterThan(5);

  const filter = page.locator(".rangefilter");
  await expect(filter).toBeVisible();
  const labelBefore = (await filter.locator(".rangefilter-label").textContent()) ?? "";
  const seenBefore = embeds.length;

  // fill() does not raise the event a range slider needs; Solid listens on
  // "input", so set the value and dispatch it.
  await page.evaluate(() => {
    const el = document.querySelector(".rangefilter input[type='range']") as HTMLInputElement;
    el.value = "330";
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });

  await expect(filter.locator(".rangefilter-label")).not.toHaveText(labelBefore);

  // A narrowed window must reach the cards: the embed that carries them is
  // re-requested with a begin inside the trace, and they still paint after it.
  await expect
    .poll(() => embeds.slice(seenBefore).some((u) => /[?&]begin=(?!0\b)\d+/.test(u)), {
      timeout: 60_000,
    })
    .toBe(true);
  await expect
    .poll(async () => paintedCount(await cardTexts(page)), { timeout: 60_000 })
    .toBeGreaterThan(5);
});

// Which plot columns have the bottleneck pink, in the top strip and in the lane
// of the one process that loses exactly what the run loses.
async function pinkColumns(page: Page): Promise<{ strip: string; lane: string }> {
  return page.evaluate(() => {
    const read = (c: HTMLCanvasElement, x0: number, y: number) => {
      const dpr = window.devicePixelRatio || 1;
      const w = Math.floor((c.width - x0 * dpr) / dpr);
      if (w <= 0) return ""; // not laid out yet
      const d = c.getContext("2d")!.getImageData(x0 * dpr, y * dpr, w * dpr, 1).data;
      let out = "";
      for (let i = 0; i < d.length; i += 4 * dpr) {
        out += d[i] - d[i + 1] > 40 && d[i + 2] - d[i + 1] > 15 ? "#" : ".";
      }
      return out;
    };
    const strip = document.querySelector<HTMLCanvasElement>(".bn-strip canvas")!;
    const main = document.querySelector<HTMLCanvasElement>(".canvas-wrap canvas")!;
    const row = [...document.querySelectorAll(".bn-row")].findIndex((r) =>
      r.classList.contains("on"),
    );
    const gutter = main.clientWidth - strip.clientWidth;
    // ruler 46, host row 18 + gap 6, then the first process
    return { strip: read(strip, 0, row * 22 + 4), lane: read(main, gutter, 46 + 24 + 3) };
  });
}

test("bottlenecks: pick one, zoom to its worst moment, and clear", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  const { runs } = await (await page.request.get("/api/runs")).json();
  const [diagnosed, plain] = runs.map((r: { id: string }) => r.id).sort();
  // It opens on the timeline with the worst one picked; the link names neither.
  await page.goto(`/?run=${diagnosed}`);
  const items = page.locator(".bn-main");
  const rows = page.locator(".bn-row");
  const moments = page.locator(".bn-moment");
  // Eight rows in the table, one of them with a pattern nobody knows.
  await expect(items).toHaveCount(7);
  await expect(page.locator(".bn-panel")).not.toContainText("Not understood");
  await expect(items.first()).toContainText("62% of the run");
  await expect(items.first()).toContainText("Steady, all through the run");
  await expect(rows.first()).toHaveAttribute("aria-pressed", "true");
  await expect(items.nth(1)).toHaveAttribute("aria-pressed", "false");

  // The strip and the lane share one axis, before and after every zoom and pan.
  // An edge pixel is only partly lost, and may look pink on one background only.
  const count = (s: string) => s.split("#").length - 1;
  const edges = (s: string) => [...s].flatMap((c, i) => (c === (s[i - 1] ?? ".") ? [] : [i]));
  const aligned = async () => {
    const { strip, lane } = await pinkColumns(page);
    const [a, b] = [edges(strip), edges(lane)];
    return count(strip) > 5 && a.length === b.length && a.every((x, i) => Math.abs(x - b[i]) <= 1);
  };
  await expect.poll(aligned).toBe(true);

  // A row in the strip picks too, and only the picked one is open.
  await rows.nth(1).click();
  await expect(items.nth(1)).toHaveAttribute("aria-pressed", "true");
  await expect(items.first()).toHaveAttribute("aria-pressed", "false");
  await expect(page).toHaveURL(/bottleneck=2/);
  await expect(moments).toHaveCount(2);
  await expect(moments.first()).toContainText("100% lost");
  await expect.poll(aligned).toBe(true);
  const full = count((await pinkColumns(page)).strip);
  // A fresh page measures at another width, which can move the two edges a pixel.
  const isFull = async () => Math.abs(count((await pinkColumns(page)).strip) - full) <= 2;

  await moments.nth(1).click();
  await expect(moments.nth(1)).toHaveClass(/on/);
  await expect.poll(async () => count((await pinkColumns(page)).strip)).toBeGreaterThan(full + 20);
  await expect.poll(aligned).toBe(true);
  const plot = (await page.locator(".bn-strip canvas").boundingBox())!;
  const middle = plot.x + plot.width / 2;
  await page.mouse.move(middle, plot.y + 200);
  await page.mouse.down();
  await page.mouse.move(middle + 90, plot.y + 200, { steps: 4 });
  await page.mouse.up();
  await expect.poll(aligned).toBe(true);

  // Zoomed in, one wait is one block with an edge: no window is wider than it.
  expect(edges((await pinkColumns(page)).strip)).toHaveLength(2);

  // Hovering names every bottleneck at that time.
  await page.mouse.move(middle, plot.y + 8);
  await expect(page.locator(".bn-tip")).toContainText("Reads wait");
  await expect(page.locator(".bn-tip")).toContainText("Checkpoints stall");
  await expect(page.locator(".bn-tip")).toContainText("100% lost");

  // The strip shows five, and the rest on demand.
  await expect(rows).toHaveCount(5);
  await page.getByRole("button", { name: "2 more" }).click();
  await expect(rows).toHaveCount(7);
  await page.getByRole("button", { name: "Show fewer" }).click();
  await expect(rows).toHaveCount(5);

  // Esc clears; the lanes and both rows go quiet.
  await page.keyboard.press("Escape");
  await expect(page.locator(".bn-main[aria-pressed=true]")).toHaveCount(0);
  await expect(page).not.toHaveURL(/bottleneck=/);
  await expect.poll(async () => count((await pinkColumns(page)).lane)).toBe(0);

  // A link opens on its item; a view it names wins over the timeline.
  await page.goto(`/?run=${diagnosed}&bottleneck=2`);
  await expect(page).toHaveURL(/view=timeline/);
  await expect(items.nth(1)).toHaveAttribute("aria-pressed", "true");
  // Not moved since the zoom, so clearing goes back to where the reader was.
  await expect.poll(isFull).toBe(true);
  await moments.first().click();
  await expect.poll(isFull).toBe(false);
  await items.nth(1).click();
  await expect.poll(isFull).toBe(true);
  await page.goto(`/?run=${diagnosed}&view=overview&bottleneck=2`);
  await expect(items.nth(1)).toHaveAttribute("aria-pressed", "true");
  await expect(items.nth(1)).toBeHidden();

  // A run without tables looks as it did before they existed.
  const answered = page.waitForResponse(/\/api\/viz\/bottlenecks/);
  await page.goto(`/?run=${plain}&view=timeline&bottleneck=1`);
  expect(await (await answered).json()).toEqual({ bottlenecks: [] });
  await expect(page.locator(".bn-panel, .bn-strip")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("both themes paint and the choice survives a reload", async ({ page }) => {
  // Headless Chromium prefers light, and with no stored choice the app follows
  // the OS, so a fresh page is light.
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  const lightBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);

  // A stored choice wins over the OS preference, and a reload keeps it. No init
  // script here: it would run again on the reload and overwrite the choice.
  await page.evaluate(() => localStorage.setItem("dftracer:theme", "dark"));
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const darkBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(darkBg).not.toBe(lightBg);

  await expect(page.locator("nav.leftnav")).toBeVisible();
  await expect(page.locator(".runs-bar")).toBeVisible();
});

test("the entry bundle stays small and the heavy view loads on demand", async ({ page }) => {
  await boot(page, "dark");
  await expect(page.locator(".runs-bar")).toBeVisible();
  await page.waitForTimeout(1500);

  // Boot must not pay for cytoscape or the Arrow decoder. The entry chunk is
  // ~69 KB gzipped when both are split out and ~278 KB when they are not, so a
  // transfer above 120 KB means one of them got merged back into the entry.
  const entry = await page.evaluate(() =>
    performance
      .getEntriesByType("resource")
      .filter((e) => /\.js$/.test(e.name) && /\/assets\/index-/.test(e.name))
      .map((e) => (e as PerformanceResourceTiming).transferSize),
  );
  expect(entry.length).toBe(1);
  expect(entry[0]).toBeLessThan(120_000);

  // Opening the view loads its chunk and it draws.
  // The synthetic trace has no provenance records, so the view shows its empty
  // state; what matters here is that the chunk arrived and the view mounted.
  await page.locator('nav.leftnav a[href*="view=provenance"]').first().click();
  await expect(page.locator(".prov")).toBeVisible({ timeout: 30_000 });
  const chunks = await page.evaluate(() =>
    performance.getEntriesByType("resource").map((e) => e.name.split("/").pop() ?? ""),
  );
  expect(chunks.some((n) => n.startsWith("ProvTab-"))).toBe(true);
});
