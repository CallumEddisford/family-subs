import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { join } from "node:path";
import { readFileSync, realpathSync } from "node:fs";

const password = "synthetic-browser-password";
const media = join(process.env.FAMILYSUBS_TEST_ROOT, "media");
const headers = { "X-FamilySubs": "1" };
const publishedImages = new Set([
  "combine",
  "preview",
  "mobile",
  "library",
  "language-picker",
]);
const screenshot = async (page, name) => {
  if (process.env.UPDATE_SCREENSHOTS) {
    const save = page.locator('#settings-form button[type="submit"]');
    if (await save.count()) await expect(save).toBeEnabled();
    await expect(page.locator("#toast")).toBeHidden({ timeout: 7000 });
    await page.mouse.move(0, 0);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: `${publishedImages.has(name) ? "docs/images" : "test-results/screenshots"}/${name}.png`,
      fullPage: (await page.locator("dialog[open]").count()) === 0,
      animations: "disabled",
    });
  }
};
async function pickLanguage(page, field, code) {
  await page.locator(`[data-language-field="${field}"]`).click();
  await expect(page.locator("#language-picker-dialog")).toBeVisible();
  await page
    .getByRole("combobox", { name: "Search languages", exact: true })
    .fill(code);
  await page.locator(`[data-language-code="${code}"]`).click();
  await expect(page.locator("#language-picker-dialog")).toBeHidden();
  await expect(page.locator(`#${field}`)).toHaveValue(code);
}

async function accessible(page, { full = false } = {}) {
  const audit = new AxeBuilder({ page });
  if (!full) audit.withTags(["wcag2a", "wcag2aa", "wcag21aa"]);
  const results = await audit.analyze();
  expect(
    results.violations,
    JSON.stringify(results.violations, null, 2),
  ).toEqual([]);
}

function expectDownloadName(download, filename, browserName) {
  // Linux WebKit 2388 changes spaces to underscores in both headers and download
  // attributes: https://github.com/microsoft/playwright/issues/44130.
  // Keep the original name valid when the bundled browser receives the upstream fix.
  const names = [filename];
  if (browserName === "webkit" && process.platform === "linux")
    names.push(filename.replaceAll(" ", "_"));
  expect(names).toContain(download.suggestedFilename());
}

async function expectPosterAboveFallback(poster) {
  await expect(poster.locator("img")).toBeVisible();
  await expect
    .poll(() => poster.locator("img").evaluate((img) => img.naturalWidth))
    .toBeGreaterThan(0);
  for (const selector of [".poster-lettering"]) {
    const topElement = await poster.locator(selector).evaluate((label) => {
      const box = label.getBoundingClientRect();
      return document.elementFromPoint(
        box.x + box.width / 2,
        box.y + box.height / 2,
      )?.tagName;
    });
    expect(topElement).toBe("IMG");
  }
}

test("first-run setup, safe settings, real processing, preview, navigation and mobile sign-out", async ({
  page,
  browserName,
}) => {
  test.setTimeout(180_000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/api/catalog/*/poster", (route) =>
    route.fulfill({
      contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300"><rect width="200" height="300" fill="#172033"/><text x="20" y="160" fill="#ffffff" font-family="sans-serif" font-size="27" font-weight="600">A Place<tspan x="20" dy="34">Between</tspan></text></svg>',
    }),
  );
  await page.goto("/#setup=browser-test-setup");
  await expect(
    page
      .getByRole("main")
      .getByRole("heading", { level: 1, name: "Set up Family Subs" }),
  ).toBeVisible();
  await expect(page.locator(".skip-link")).toBeHidden();
  await accessible(page, { full: true });
  await screenshot(page, "setup");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Set password" }).click();
  await expect(
    page.getByRole("heading", { name: "Welcome to Family Subs" }),
  ).toBeVisible();
  await accessible(page);
  await screenshot(page, "welcome");
  await expect(page.locator("#mobile-logout")).toBeHidden();
  await page.getByRole("button", { name: "See a subtitle example" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.locator("#preview-cues")).toContainText(
    "Let's watch a film together tonight.",
  );
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Connect your library" }).click();
  await page
    .getByLabel("One folder per line")
    .fill(join(media, "missing-folder"));
  await page.getByRole("button", { name: "Save & open library" }).click();
  await expect(page.locator("#settings-error")).toContainText(
    "Folder not found",
  );
  await page
    .getByRole("button", { name: "Check folders", exact: true })
    .click();
  await expect(page.locator("#folder-results")).toContainText(
    "Folder not found",
  );
  await page.getByRole("button", { name: "Browse folders" }).click();
  await expect(page.locator("#folder-error")).toContainText("Folder not found");
  await expect(
    page.getByRole("button", { name: "Use this folder" }),
  ).toBeDisabled();
  await page.getByLabel("Folder location", { exact: true }).fill(media);
  await page.getByRole("button", { name: "Open folder", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Use this folder" }),
  ).toBeEnabled();
  await page
    .getByLabel("Folder location", { exact: true })
    .fill(join(media, "another"));
  await expect(page.locator("#use-folder")).toBeDisabled();
  await expect(page.locator("#folder-up")).toBeDisabled();
  await page.getByLabel("Folder location", { exact: true }).fill(media);
  await page.getByLabel("Folder location", { exact: true }).press("Enter");
  await page.getByRole("button", { name: "Up one folder" }).click();
  await page
    .locator("#folder-list")
    .getByRole("button", { name: "media", exact: false })
    .click();
  await expect(page.getByLabel("Folder location", { exact: true })).toHaveValue(
    realpathSync(media),
  );
  await accessible(page);
  await screenshot(page, "folder-picker");
  await page.getByRole("button", { name: "Use this folder" }).click();
  await expect(page.locator("#folder-dialog")).not.toBeVisible();
  await expect(page.locator("#folder-results")).toContainText(
    "subtitle saving checked",
  );
  // Remove the deliberately invalid entry; selecting a folder preserves other entries.
  await page.getByLabel("One folder per line").fill(media);
  await page
    .getByRole("button", { name: "Check folders", exact: true })
    .click();
  await expect(page.locator("#folder-results")).toContainText(
    "subtitle saving checked",
  );
  await page.getByRole("button", { name: "Library", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Settings", exact: true }),
  ).toBeVisible();
  await expect(page.locator("#toast")).toContainText("Save your settings");
  await page.getByRole("button", { name: "Save & open library" }).click();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  // Let newly created fixture files pass the normal stability window without waiting a minute.
  await page.request.put("/api/settings", {
    headers,
    data: { stable_seconds: 0 },
  });
  await page.getByRole("button", { name: "Refresh library" }).click();
  await expect(page.locator(".catalog-card")).toHaveCount(7);
  const sortControl = page.locator("#library-sort");
  const customPicker = await page.evaluate(() =>
    CSS.supports("appearance", "base-select"),
  );
  await sortControl.focus();
  if (customPicker) await sortControl.press("Space");
  await expect(sortControl).toHaveJSProperty("value", "title");
  await screenshot(page, "select-menu");
  if (customPicker) await sortControl.press("Escape");
  await expect(sortControl).toBeFocused();
  await sortControl.selectOption("year");
  await expect(sortControl).toHaveValue("year");
  await sortControl.selectOption("title");
  await accessible(page);
  const openMovie = page.getByRole("button", {
    name: "Open A Place Between",
    exact: true,
  });
  await expectPosterAboveFallback(openMovie.locator(".poster"));
  await openMovie.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "A Place Between", exact: true }),
  ).toBeVisible();
  await expect(page.locator("#content")).toBeFocused();
  await expect(page.locator("#content")).toHaveCSS("outline-style", "none");
  // macOS WebKit follows the system's reduced tab order; Option-Tab includes buttons.
  await page.keyboard.press(
    browserName === "webkit" && process.platform === "darwin"
      ? "Alt+Tab"
      : "Tab",
  );
  const backToLibrary = page.getByRole("button", { name: "Back to library" });
  await expect(backToLibrary).toBeFocused();
  await expect(backToLibrary).toHaveCSS("outline-style", "solid");
  await expect(backToLibrary).toHaveCSS("outline-width", "3px");
  await expectPosterAboveFallback(page.locator(".detail-poster"));
  await screenshot(page, "movie");
  const detailURL = page.url();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "A Place Between", exact: true }),
  ).toBeVisible();
  await expect(page.locator("#content")).toBeFocused();
  await expect(page.locator("#content")).toHaveCSS("outline-style", "none");
  await accessible(page);
  await page
    .getByRole("button", { name: "Create subtitles", exact: false })
    .click();
  await expect(
    page.getByRole("button", { name: "Preview", exact: true }),
  ).toBeVisible({ timeout: 15_000 });
  await page.route("**/api/jobs/*/preview?*", async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    await route.fulfill({
      response,
      json: {
        ...data,
        notes: ["Used another source after a download failed."],
      },
    });
  });
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await expect(page.locator("#preview-count")).toHaveText(
    "1–50 of 65 captions",
  );
  await expect(page.locator("#preview-cues")).toContainText(
    "最好的故事，一起看。\nThe best stories are the ones we share.",
  );
  await expect(page.locator("#preview-warning .notice.warning")).toHaveCount(0);
  await expect(page.locator("#preview-filename")).toContainText(".mul.srt");
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download SRT" }).click();
  const download = await downloaded;
  expectDownloadName(
    download,
    "A Place Between.familysubs-zh-Hant-TW-en.mul.srt",
    browserName,
  );
  expect(readFileSync(await download.path(), "utf8")).toContain(
    "最好的故事，一起看。\nThe best stories",
  );
  await expect(page.locator("#preview-warning summary")).toHaveText("Details");
  await page.locator("#preview-warning summary").click();
  await expect(page.locator("#preview-warning")).toContainText(
    "Used another source",
  );
  await page.locator("#preview-warning summary").click();
  await accessible(page);
  const footer = await page
    .locator("#preview-dialog .dialog-footer")
    .boundingBox();
  expect(footer.y + footer.height).toBeLessThanOrEqual(1100);
  await screenshot(page, "preview");
  await page.getByRole("button", { name: "Next 50 captions" }).click();
  await expect(page.locator("#preview-count")).toHaveText(
    "51–65 of 65 captions",
  );
  await page.getByRole("button", { name: "Previous 50" }).click();
  await expect(page.locator("#preview-count")).toHaveText(
    "1–50 of 65 captions",
  );
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Back to library" }).click();
  await page.goBack();
  await expect(page).toHaveURL(detailURL);
  await expect(
    page.getByRole("heading", { name: "A Place Between", exact: true }),
  ).toBeVisible();
  await page.goForward();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  await screenshot(page, "library");
  await page.getByRole("searchbox").fill("nothing matches this");
  await expect(
    page.getByRole("heading", { name: "Nothing here yet" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Clear search & filters" }).click();
  await expect(page.locator(".catalog-card")).toHaveCount(7);
  await expect(page.getByRole("searchbox")).toHaveValue("");
  await expect(page.locator("#library-status")).toHaveValue("all");
  await expect(page.locator("#library-kind")).toHaveValue("all");
  await page.getByRole("button", { name: "Activity", exact: true }).click();
  await expect(page.locator(".job")).toHaveCount(1);
  await expect(page.locator("#worker-status")).toBeHidden();
  await expect(page.locator(".job .activity-artwork")).toHaveCount(1);
  await expectPosterAboveFallback(page.locator(".activity-poster"));
  await expect(page.locator(".job .job-details")).not.toHaveAttribute(
    "open",
    "",
  );
  await expect(page.locator(".job")).not.toContainText("Processing details");
  await page.locator(".job .job-details summary").click();
  await expect(page.locator(".job-details-body")).toBeVisible();
  await page.locator(".job .job-details summary").click();
  await accessible(page);
  await screenshot(page, "activity");
  await page
    .getByRole("combobox", { name: "Status", exact: true })
    .selectOption("failed");
  await expect(
    page.getByRole("heading", { name: "No matching activity" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Show all activity" }).click();
  await expect(page.locator(".job")).toHaveCount(1);
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page
    .locator(".optional-settings")
    .evaluateAll((nodes) => nodes.forEach((node) => (node.open = true)));
  await accessible(page);
  await page
    .locator(".optional-settings")
    .evaluateAll((nodes) => nodes.forEach((node) => (node.open = false)));
  await pickLanguage(page, "settings-top", "en");
  await page
    .getByRole("button", { name: "Save settings", exact: true })
    .click();
  await expect(page.locator("#settings-error")).toContainText(
    "Choose two different languages",
  );
  await page.getByRole("button", { name: "Discard changes" }).click();
  await expect(page.locator("#settings-top")).toHaveValue("zh-Hant");
  await expect(
    page.getByRole("button", { name: "Top line", exact: true }),
  ).toHaveText("Traditional Chinese");
  const advanced = page
    .locator(".optional-settings")
    .filter({ has: page.locator("summary span", { hasText: /^Advanced$/ }) });
  await advanced.locator("summary").focus();
  await page.keyboard.press("Enter");
  await expect(advanced).toHaveAttribute("open", "");
  const waitField = page.getByLabel("Wait after a file changes (seconds)", {
    exact: true,
  });
  await expect(page.locator(".settings-actions")).toBeHidden();
  await waitField.fill("0");
  await expect(page.locator(".settings-actions")).toBeVisible();
  await expect(
    page.getByRole("button", {
      name: "Decrease Wait after a file changes (seconds)",
      exact: true,
    }),
  ).toBeDisabled();
  await page
    .getByRole("button", {
      name: "Increase Wait after a file changes (seconds)",
      exact: true,
    })
    .click();
  await expect(waitField).toHaveValue("1");
  await waitField.fill("3600");
  await expect(
    page.getByRole("button", {
      name: "Increase Wait after a file changes (seconds)",
      exact: true,
    }),
  ).toBeDisabled();
  await expect(page.locator("#save-state")).toContainText("Unsaved");
  await page.getByRole("button", { name: "Discard changes" }).click();
  await page.getByText("Subtitle downloads", { exact: true }).click();
  for (const provider of ["subdl", "subsource"]) {
    await page
      .locator(`[name="${provider}_key"]`)
      .fill(`synthetic-${provider}-key`);
    await page
      .getByRole("button", {
        name: `Show ${provider === "subdl" ? "SubDL" : "SubSource"} API key`,
        exact: true,
      })
      .click();
    await expect(page.locator(`[name="${provider}_key"]`)).toHaveAttribute(
      "type",
      "text",
    );
    await page.locator(`[name="${provider}_enabled"]`).check();
  }
  await page
    .getByRole("button", { name: "Save settings", exact: true })
    .click();
  await expect(page.locator("#save-state")).toHaveText("All changes saved.");
  await expect(page.locator('[name="subdl_key"]')).toHaveAttribute(
    "type",
    "password",
  );
  await page.reload();
  await page.getByText("Subtitle downloads", { exact: true }).click();
  for (const provider of ["subdl", "subsource"]) {
    await expect(page.locator(`[name="${provider}_enabled"]`)).toBeChecked();
    await expect(page.locator(`[name="${provider}_key"]`)).toHaveValue("");
    await expect(page.locator(`[name="${provider}_key"]`)).toHaveAttribute(
      "placeholder",
      "Saved · leave blank to keep",
    );
    await page.locator(`[name="${provider}_enabled"]`).uncheck();
    await page.locator(`[data-clear="${provider}_key"]`).click();
  }
  await page
    .getByRole("button", { name: "Save settings", exact: true })
    .click();
  await expect(page.locator("#save-state")).toHaveText("All changes saved.");
  const providerSettings = await (
    await page.request.get("/api/settings")
  ).json();
  expect(providerSettings.settings.subdl_key_configured).toBe(false);
  expect(providerSettings.settings.subsource_key_configured).toBe(false);
  expect(providerSettings.settings.translation_enabled).toBe(false);
  await screenshot(page, "providers");
  await page.getByText("Subtitle downloads", { exact: true }).click();
  await screenshot(page, "settings");
  await page.getByRole("button", { name: "Overview", exact: true }).click();
  const refreshIcon = page
    .getByRole("button", { name: "Refresh library" })
    .locator(".ui-icon");
  await expect(refreshIcon).toBeVisible();
  const maskUrl = await refreshIcon.evaluate(
    (element) => getComputedStyle(element).maskImage,
  );
  expect(maskUrl).toContain("/static/icons/refresh-cw.svg");
  const iconResponse = await page.request.get("/static/icons/refresh-cw.svg");
  expect(iconResponse.ok()).toBe(true);
  expect(await iconResponse.text()).toContain("@license lucide-static");
  await screenshot(page, "overview");
  await page.getByRole("button", { name: "Library", exact: true }).click();
  await page
    .getByRole("button", { name: "Open Harbour Days", exact: true })
    .click();
  await expect(page.locator(".episode-table tbody tr")).toHaveCount(2);
  await page.getByRole("button", { name: "Season 2" }).click();
  await expect(page.locator(".episode-name")).toHaveText("Coming Back");
  await page.reload();
  await expect(page.locator(".episode-name")).toHaveText("Coming Back");
  await page.getByRole("button", { name: "Season 1" }).click();
  await accessible(page);
  await screenshot(page, "tv");
  const fileDetails = page.locator(".file-details").first();
  await fileDetails.locator("summary").click();
  const previousDetails = await fileDetails.elementHandle();
  await page.request.put("/api/settings", { headers, data: { paused: true } });
  // A changed dashboard forces a background render; expanded notes and focus survive it.
  await expect
    .poll(() => previousDetails.evaluate((node) => node.isConnected), {
      timeout: 12_000,
    })
    .toBe(false);
  await expect(page.locator("#worker-status")).toBeHidden();
  await expect(fileDetails).toHaveAttribute("open", "");
  await expect(fileDetails.locator("summary")).toBeFocused();
  await page.request.put("/api/settings", { headers, data: { paused: false } });
  await page
    .locator('.episode-actions [data-action="choose-languages"]')
    .first()
    .click();
  await expect(page.locator("#language-dialog")).toBeVisible();
  await accessible(page);
  await screenshot(page, "languages");
  await expect(page.locator("#custom-languages")).toBeHidden();
  await expect(page.locator("#usual-language-pair")).toContainText("English");
  await page.locator("#use-default-languages").uncheck();
  await expect(page.locator("#custom-languages")).toBeVisible();
  const topChoice = page.locator('[data-language-field="video-top"]');
  await topChoice.focus();
  await topChoice.press("Space");
  await expect(page.locator("#language-picker-dialog")).toBeVisible();
  await accessible(page);
  await screenshot(page, "language-menu");
  await page.keyboard.press("Escape");
  await expect(page.locator("#language-dialog")).toBeVisible();
  await expect(topChoice).toBeFocused();
  await pickLanguage(page, "video-top", "en");
  await page
    .getByRole("button", { name: "Create subtitles", exact: true })
    .last()
    .click();
  await expect(page.locator("#language-error")).toContainText("different");
  await page.locator("#cancel-languages").click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".episode-table tbody tr")).toHaveCount(2);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await accessible(page);
  await screenshot(page, "mobile-tv");
  await page
    .locator('.episode-actions [data-action="choose-languages"]')
    .first()
    .click();
  await accessible(page);
  await screenshot(page, "mobile-languages");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Activity", exact: true }).click();
  await accessible(page);
  await screenshot(page, "mobile-activity");
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await accessible(page);
  const mobileFooter = await page
    .locator("#preview-dialog .dialog-footer")
    .boundingBox();
  expect(mobileFooter.y + mobileFooter.height).toBeLessThanOrEqual(844);
  await screenshot(page, "mobile-preview");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByText("Subtitle downloads", { exact: true }).click();
  await accessible(page);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await screenshot(page, "mobile-settings");
  await page.getByRole("button", { name: "Browse folders" }).click();
  await expect(
    page.getByRole("button", { name: "Use this folder" }),
  ).toBeEnabled();
  await accessible(page);
  expect(
    await page
      .locator("#folder-dialog")
      .evaluate((node) => node.scrollWidth <= node.clientWidth),
  ).toBe(true);
  await screenshot(page, "mobile-folder-picker");
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Library", exact: true }).click();
  await expect(page.locator(".catalog-card")).toHaveCount(7);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await accessible(page);
  await screenshot(page, "mobile");
  await page.getByRole("button", { name: "Overview", exact: true }).click();
  await accessible(page);
  for (const navIcon of await page.locator("nav .nav-icon").all()) {
    await expect(navIcon).toBeVisible();
    expect((await navIcon.boundingBox()).width).toBeGreaterThanOrEqual(18);
  }
  await screenshot(page, "mobile-overview");
  await page
    .getByRole("button", { name: "Sign out of Family Subs", exact: true })
    .click();
  await expect(
    page
      .getByRole("main")
      .getByRole("heading", { level: 1, name: "Welcome back" }),
  ).toBeVisible();
  await expect(page.locator(".skip-link")).toBeHidden();
  await accessible(page, { full: true });
  await screenshot(page, "login");
  await page.getByLabel("Password", { exact: true }).fill("wrong-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("#auth-error")).toHaveText("Incorrect password");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("#shell")).toBeVisible();
  expect(errors).toEqual([]);
});

test("polished empty, error, artwork and activity states at desktop and narrow widths", async ({
  page,
}) => {
  test.setTimeout(120_000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const status = await (await page.request.get("/api/status")).json();
  await page.request.post(status.configured ? "/api/login" : "/api/setup", {
    headers,
    data: { password, setup_token: "browser-test-setup" },
  });
  await page.request.put("/api/settings", {
    headers,
    data: { roots: [media], stable_seconds: 0 },
  });
  await page.request.post("/api/scan", { headers });
  await expect
    .poll(
      async () => (await (await page.request.get("/api/catalog")).json()).total,
    )
    .toBe(7);
  const catalog = await (await page.request.get("/api/catalog")).json();
  const original = {
    item_id: "synthetic-layout-item",
    catalog_key: catalog.entries[0].key,
    languages: "zh-Hant,en",
    options: "{}",
    created: Date.now() / 1000,
    poster: "/api/catalog/synthetic/poster",
    output: "/synthetic-layout.srt",
  };
  const states = [
    "running",
    "queued",
    "review",
    "failed",
    "blocked",
    "done",
    "cancelled",
  ];
  const jobs = states.map((state, index) => ({
    ...original,
    id: 900 + index,
    state,
    title: [
      "A Place Between",
      "Sunday, Together",
      "Harbour Days · A Letter That Took the Scenic Route Around the Coast",
      "The Quiet Coast",
      "Small Hours",
      "Across the Blue",
      "Wildflower",
    ][index],
    progress: state === "running" ? 45 : 100,
    stage: state === "running" ? "Finding subtitles" : "",
    message:
      state === "failed"
        ? "The media folder is unavailable. Check that your drive is connected."
        : state === "blocked"
          ? "No Traditional Chinese subtitles were found. Add a subtitle file or enable another source."
          : state === "done"
            ? "65 captions saved"
            : "",
    warnings: JSON.stringify(
      state === "review"
        ? [
            "The subtitle tracks drift apart near the end. All available alternatives were checked.",
          ]
        : [],
    ),
    notes: JSON.stringify(
      state === "done" ? ["Used the subtitles included in your video."] : [],
    ),
    output: ["review", "done"].includes(state) ? original.output : null,
    poster: index === 2 ? "/api/catalog/unavailable/poster" : original.poster,
  }));
  await page.route("**/api/catalog/*/poster", (route) =>
    route.request().url().includes("/unavailable/")
      ? route.abort()
      : route.fulfill({
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300"><rect width="200" height="300" fill="#172033"/></svg>',
        }),
  );
  await page.route("**/api/jobs?*", (route) =>
    route.fulfill({ json: { jobs, total: jobs.length, offset: 0, limit: 50 } }),
  );
  await page.goto("/#activity");
  await expect(page.locator(".job")).toHaveCount(7);
  await expect(
    page.getByRole("button", { name: "Pause", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".job").nth(2).locator("img")).toBeHidden();
  await expect(
    page.locator(".job").nth(2).locator(".poster-lettering"),
  ).toBeVisible();
  await expect(page.getByRole("progressbar")).toHaveAttribute("value", "45");
  await expect(
    page.getByRole("button", { name: "Refresh library" }),
  ).toHaveCount(0);
  await accessible(page);
  await screenshot(page, "activity-states");
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    // Wider system fonts must not push Settings past the edge of the phone.
    const navigation = page.getByRole("navigation", {
      name: "Main navigation",
    });
    const signOut = await page.locator("#mobile-logout").boundingBox();
    expect((await navigation.boundingBox()).y).toBeGreaterThanOrEqual(
      signOut.y + signOut.height,
    );
    const { needed, available } = await navigation.evaluate((nav) => {
      const buttons = nav.querySelectorAll("button");
      for (const button of buttons) button.style.letterSpacing = "0.08em";
      const widths = { needed: nav.scrollWidth, available: nav.clientWidth };
      for (const button of buttons) button.style.letterSpacing = "";
      return widths;
    });
    expect(needed).toBeLessThanOrEqual(available);
    await accessible(page);
  }
  await screenshot(page, "narrow-activity-states");
  await page.unroute("**/api/jobs?*");
  await page.route("**/api/jobs?*", (route) =>
    route.fulfill({ json: { jobs: [], total: 0, offset: 0, limit: 50 } }),
  );
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "No activity yet" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Pause", exact: true }),
  ).toBeHidden();
  await accessible(page);
  await expect(page.locator("#activity-status")).toBeHidden();
  await screenshot(page, "empty-activity");
  await page.getByRole("button", { name: "Library", exact: true }).click();
  await expect(page.locator(".catalog-card")).toHaveCount(7);
  await expect(page.locator(".library-tabs")).toBeHidden();
  await expect(page.locator(".catalog-pagination")).toBeHidden();
  const dashboard = await (await page.request.get("/api/dashboard")).json();
  await page.route("**/api/dashboard", (route) =>
    route.fulfill({ json: { ...dashboard, scanning: true } }),
  );
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Refresh library" }),
  ).toBeDisabled();
  await expect(page.locator("#worker-status")).toBeHidden();
  await expect(page.locator("#catalog-sync-note")).toContainText(
    "Updating your library",
  );
  await page.unroute("**/api/dashboard");
  await page.reload();
  const entry = catalog.entries[0];
  const detail = await (
    await page.request.get(`/api/catalog/${entry.key}`)
  ).json();
  await page.route(`**/api/catalog/${entry.key}`, (route) =>
    route.fulfill({
      json: {
        ...detail,
        entry: { ...detail.entry, available_count: 0 },
        files: detail.files.map((file) => ({
          ...file,
          available: false,
          state: "unavailable",
        })),
      },
    }),
  );
  await page
    .getByRole("button", { name: `Open ${entry.title}`, exact: true })
    .click();
  await expect(
    page
      .locator(".episode-actions")
      .getByRole("button", { name: "Check folders" }),
  ).toBeVisible();
  await accessible(page);
  await screenshot(page, "unavailable-video");
  await page
    .locator(".episode-actions")
    .getByRole("button", { name: "Check folders" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Settings", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Refresh library" }),
  ).toHaveCount(0);
  await page.unroute(`**/api/catalog/${entry.key}`);
  await page.getByRole("button", { name: "Library", exact: true }).click();
  await page.getByRole("searchbox").fill("No matching title");
  await expect(
    page.getByRole("heading", { name: "Nothing here yet" }),
  ).toBeVisible();
  await accessible(page);
  await screenshot(page, "empty-library");
  await page.getByRole("button", { name: "Clear search & filters" }).click();
  await page.route("**/api/dashboard", (route) => route.abort());
  await page.getByRole("button", { name: "Activity", exact: true }).click();
  await expect(page.locator("#worker-status")).toContainText("Connection lost");
  await expect(
    page.getByRole("button", { name: "Try again", exact: true }),
  ).toBeVisible();
  await accessible(page);
  await expect(page.locator("#worker-status")).toBeHidden();
  await screenshot(page, "connection-error");
  await page.unroute("**/api/dashboard");
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "No activity yet" }),
  ).toBeVisible();
  await expect(page.locator("#worker-status")).toBeHidden();
  expect(errors).toEqual([]);
});

async function signIn(page) {
  const status = await (await page.request.get("/api/status")).json();
  await page.request.post(status.configured ? "/api/login" : "/api/setup", {
    headers,
    data: {
      password: "synthetic-browser-password",
      setup_token: "browser-test-setup",
    },
  });
  await page.request.put("/api/settings", {
    headers,
    data: {
      roots: [media],
      stable_seconds: 0,
      paused: true,
      auto_process: false,
      subdl_enabled: false,
      subsource_enabled: false,
      opensubtitles_enabled: false,
      translation_enabled: false,
      clear_secrets: ["plex_token"],
    },
  });
  await page.request.post("/api/scan", { headers });
  await expect
    .poll(
      async () => (await (await page.request.get("/api/catalog")).json()).total,
    )
    .toBe(7);
  await page.goto("/#settings");
  await expect(page.locator("#settings-form")).toBeVisible();
}

// Real HTTP and persistence with delayed responses to reproduce interaction races.
test("Plex folder shortcuts reveal Save and settings cannot be edited or discarded mid-save", async ({
  page,
}) => {
  await signIn(page);
  await page.route("**/api/plex/test", (route) =>
    route.fulfill({
      json: {
        libraries: [{ title: "Movies", paths: [media] }],
      },
    }),
  );
  await page
    .locator(".optional-settings > summary")
    .filter({ hasText: "Plex" })
    .click();
  await page.locator('[data-action="plex-test"]').click();
  await expect(page.locator("#plex-result")).toContainText("Connected");
  await expect(page.locator(".settings-actions")).toBeHidden();
  await page.locator('[data-action="add-folders"]').click();
  await expect(page.locator(".settings-actions")).toBeVisible();
  await expect(page.locator("#settings-form")).toHaveAttribute(
    "data-dirty",
    "true",
  );

  let release, received;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const started = new Promise((resolve) => {
    received = resolve;
  });
  await page.route("**/api/settings", async (route) => {
    if (route.request().method() !== "PUT") return route.continue();
    received();
    await gate;
    await route.continue();
  });
  await page.locator('#settings-form button[type="submit"]').click();
  await started;
  await expect(page.locator('[name="roots"]')).toBeDisabled();
  await expect(page.locator('[data-action="discard"]')).toBeDisabled();
  await page.getByRole("button", { name: "Library", exact: true }).click();
  await expect(page.locator("#settings-form")).toBeVisible();
  await expect(page.locator("#toast")).toContainText("being saved");
  release();
  await expect(page.locator(".settings-actions")).toBeHidden();
  await expect(page.locator('[name="roots"]')).toBeEnabled();
  expect(
    (await (await page.request.get("/api/settings")).json()).settings.roots,
  ).toEqual([realpathSync(media)]);
});

test("queue pause, cancel, retry, resume, generated preview and missing-file errors", async ({
  page,
}) => {
  await signIn(page);
  const entries = (await (await page.request.get("/api/catalog")).json())
    .entries;
  const entry = entries.find((row) => row.title === "The Quiet Coast");
  await page.goto(`/#library/${entry.key}`);
  await page.locator('[data-action="queue"]').click();
  await page.getByRole("button", { name: "Activity", exact: true }).click();
  const job = page
    .locator(".job")
    .filter({ hasText: "The Quiet Coast" })
    .first();
  await expect(job.locator(".badge")).toHaveText("Queued");
  await job.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(job.locator(".badge")).toHaveText("Cancelled");
  await job.getByRole("button", { name: "Try again", exact: true }).click();
  await expect(job.locator(".badge")).toHaveText("Queued");
  await page.locator('[data-action="pause"]').click();
  await expect(job.locator(".badge")).toHaveText("Ready", { timeout: 15_000 });
  await job.getByRole("button", { name: "Preview", exact: true }).click();
  await expect(page.locator("#preview-count")).toHaveText(
    "1–50 of 65 captions",
  );
  await expect(page.locator("#preview-cues")).toContainText(
    "The best stories are the ones we share.",
  );

  let release, received;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const started = new Promise((resolve) => {
    received = resolve;
  });
  await page.route("**/api/jobs/*/preview?offset=50", async (route) => {
    const response = await route.fetch();
    received();
    await gate;
    await route.fulfill({ response });
  });
  await page.getByRole("button", { name: "Next 50 captions" }).click();
  await started;
  // A native dialog loses its open attribute before the browser delivers
  // "close". Hold that event so the response reliably lands in between.
  const dialog = page.locator("#preview-dialog");
  await dialog.evaluate((node) => {
    node.addEventListener(
      "close",
      (event) => {
        event.stopImmediatePropagation();
        node.dataset.closePending = "true";
      },
      { capture: true, once: true },
    );
  });
  await page.keyboard.press("Escape");
  await expect(dialog).not.toHaveAttribute("open");
  await expect(dialog).toHaveAttribute("data-close-pending", "true");
  release();
  await expect(page.locator("#preview-more")).toBeEnabled();
  await expect(dialog).not.toHaveAttribute("open");
  await dialog.dispatchEvent("close");
  await page.unroute("**/api/jobs/*/preview?offset=50");

  await page.route("**/api/jobs/*/preview?offset=0", (route) =>
    route.fulfill({
      status: 404,
      json: { detail: "Subtitle is unavailable in your configured folders" },
    }),
  );
  await job.getByRole("button", { name: "Preview", exact: true }).click();
  await expect(page.locator("#toast")).toContainText("Subtitle is unavailable");
  await expect(page.locator("#preview-dialog")).not.toHaveAttribute("open");
});

test("late language and provider replies do not reopen a previous view or crash after sign-out", async ({
  page,
}) => {
  await signIn(page);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const entry = (await (await page.request.get("/api/catalog")).json())
    .entries[0];
  await page.goto(`/#library/${entry.key}`);
  let release, received;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const started = new Promise((resolve) => {
    received = resolve;
  });
  await page.route("**/api/items/*/languages", async (route) => {
    const response = await route.fetch();
    received();
    await gate;
    await route.fulfill({ response });
  });
  await page.locator('[data-action="choose-languages"]').first().click();
  await started;
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  release();
  await expect(page.locator("#settings-form")).toBeVisible();
  await expect(page.locator("#language-dialog")).not.toHaveAttribute("open");
  let releaseProvider, providerReceived;
  const providerGate = new Promise((resolve) => {
    releaseProvider = resolve;
  });
  const providerStarted = new Promise((resolve) => {
    providerReceived = resolve;
  });
  await page.route("**/api/plex/test", async (route) => {
    providerReceived();
    await providerGate;
    await route.fulfill({
      status: 401,
      json: { detail: "Sign in to continue" },
    });
  });
  await page
    .locator(".optional-settings > summary")
    .filter({ hasText: "Plex" })
    .click();
  await page.locator('[data-action="plex-test"]').click();
  await providerStarted;
  await page.locator("#logout").click();
  await expect(page.locator("#auth-form")).toBeVisible();
  releaseProvider();
  await expect(page.locator("#toast")).toContainText("Sign in to continue");
  await expect(page.locator("#language-dialog")).not.toHaveAttribute("open");
  expect(errors).toEqual([]);
});

test("Arabic and English keep separate reading directions, download unchanged and recover from preview errors", async ({
  page,
  browserName,
}) => {
  await signIn(page);
  await page.request.put("/api/settings", { headers, data: { paused: false } });
  const entry = (
    await (await page.request.get("/api/catalog?q=Across%20the%20Blue")).json()
  ).entries[0];
  await page.goto(`/#library/${entry.key}`);
  await page
    .getByRole("button", { name: "Choose languages", exact: true })
    .click();
  await expect(page.locator("#language-dialog")).toBeVisible();
  await page.getByLabel("Use my usual languages").uncheck();
  await pickLanguage(page, "video-top", "en");
  await pickLanguage(page, "video-bottom", "ar");
  await page.locator("#create-with-languages").click();
  await expect(
    page.getByRole("button", { name: "Preview", exact: true }),
  ).toBeVisible({ timeout: 15000 });
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  const lines = page
    .locator(".preview-cue")
    .first()
    .locator(".preview-text > span");
  await expect(lines.nth(0)).toHaveCSS("direction", "ltr");
  await expect(lines.nth(1)).toHaveCSS("direction", "rtl");
  await expect(lines.nth(1)).toHaveText("لنشاهد الفيلم معًا.");
  await page.setViewportSize({ width: 320, height: 740 });
  await expect(
    page.getByRole("button", { name: "Download SRT" }),
  ).toBeInViewport();
  await accessible(page);
  await screenshot(page, "mobile-arabic-preview");
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download SRT" }).click();
  const download = await downloaded;
  const filename = "Across the Blue.familysubs-en-ar.mul.srt";
  await expect(page.locator("#preview-filename")).toHaveText(filename);
  expectDownloadName(download, filename, browserName);
  const content = readFileSync(await download.path(), "utf8");
  expect(content).toContain(
    "The best stories are the ones we share.\nلنشاهد الفيلم معًا.",
  );
  expect(content).toBe(readFileSync(join(media, filename), "utf8"));
  await page.route("**/api/jobs/*/download", (route) =>
    route.fulfill({
      status: 404,
      json: { detail: "Subtitle is unavailable in your configured folders" },
    }),
  );
  await page.getByRole("button", { name: "Download SRT" }).click();
  await expect(page.locator("#preview-error")).toContainText(
    "Subtitle is unavailable",
  );
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page.locator("#preview-dialog")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Download SRT" }),
  ).toBeEnabled();
  await page.unroute("**/api/jobs/*/download");
  const retried = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download SRT" }).click();
  await retried;
  await expect(page.locator("#preview-error")).toBeHidden();

  await page.route("**/api/jobs/*/preview?offset=50", (route) =>
    route.fulfill({
      status: 503,
      json: { detail: "Could not load more captions. Try again." },
    }),
  );
  await page.getByRole("button", { name: "Next 50 captions" }).click();
  await expect(page.locator("#preview-error")).toContainText(
    "Could not load more captions",
  );
  await expect(page.locator("#preview-count")).toHaveText(
    "1–50 of 65 captions",
  );
  await page.unroute("**/api/jobs/*/preview?offset=50");
  await page.getByRole("button", { name: "Next 50 captions" }).click();
  await expect(page.locator("#preview-count")).toHaveText(
    "51–65 of 65 captions",
  );
  await expect(page.locator("#preview-error")).toBeHidden();
});

test("a slow status reply cannot take focus from settings being edited", async ({
  page,
}) => {
  await signIn(page);
  await page.goto("/#library");
  await expect(page.locator("#search")).toBeVisible();
  let release, received;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const started = new Promise((resolve) => {
    received = resolve;
  });
  await page.route("**/api/dashboard", async (route) => {
    const response = await route.fetch();
    received();
    await gate;
    await route.fulfill({ response });
  });
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await started;
  const folders = page.getByLabel("One folder per line");
  await folders.fill(media + "\n");
  await expect(folders).toBeFocused();
  const response = page.waitForResponse("**/api/dashboard");
  release();
  await response;
  await expect(page.locator("#tool-status")).not.toHaveText(
    "Checking media tools…",
  );
  await expect(folders).toBeFocused();
  await expect(folders).toHaveValue(media + "\n");
  await expect(
    page.getByRole("button", { name: "Save settings", exact: true }),
  ).toBeVisible();
});

test("searchable language choices explain sources, preserve settings and create Welsh/Urdu subtitles", async ({
  page,
  browserName,
}) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await signIn(page);
  const original = await page.locator("#settings-top").inputValue();
  const top = page.getByRole("button", { name: "Top line", exact: true });
  await top.click();
  const picker = page.locator("#language-picker-dialog");
  const search = page.getByRole("combobox", {
    name: "Search languages",
    exact: true,
  });
  await expect(search).toBeFocused();
  await expect(picker.getByRole("option")).toHaveCount(40);
  await search.fill("gu");
  await expect(picker.locator('[data-language-code="gu"]')).toContainText(
    "Gujarati",
  );
  await expect(picker.locator("[data-language-support]")).toContainText(
    "Film.gu.srt",
  );
  await expect(picker.locator("[data-language-support]")).toContainText(
    "No listed service",
  );
  await search.fill("there is no such language");
  await expect(picker.getByRole("option")).toHaveCount(0);
  await expect(picker.getByRole("status")).toContainText("No languages found");
  await page.keyboard.press("Escape");
  await expect(top).toBeFocused();
  await expect(page.locator("#settings-top")).toHaveValue(original);
  await expect(page.locator(".settings-actions")).toBeHidden();

  await top.click();
  await search.fill("Cymraeg");
  await expect(picker.locator('[data-language-code="cy"]')).toContainText(
    "Welsh",
  );
  await accessible(page);
  await search.press("Enter");
  await expect(page.locator("#settings-top")).toHaveValue("cy");
  await pickLanguage(page, "settings-bottom", "ur");
  const support = page.locator("#settings-language-support");
  await support.locator("summary").click();
  await expect(support).toContainText("Film.cy.srt");
  await expect(support).toContainText("Local subtitles");
  await expect(support).toContainText(
    "Welsh: Off for this language. Available from SubSource",
  );
  await expect(support).toContainText(/Translation\s*Off/);
  await page.getByText("Subtitle downloads", { exact: true }).click();
  await page.getByLabel("Use SubSource", { exact: false }).check();
  await expect(support).toContainText(
    "Welsh: SubSource. Availability varies by title.",
  );
  await page.getByLabel("Use SubSource", { exact: false }).uncheck();
  await page
    .getByRole("button", { name: "Save settings", exact: true })
    .click();
  await expect(page.locator(".settings-actions")).toBeHidden();
  await page.reload();
  await expect(page.locator("#settings-top")).toHaveValue("cy");
  await expect(page.locator("#settings-bottom")).toHaveValue("ur");
  await top.click();
  await search.fill("Portuguese");
  await expect(picker.locator('[data-language-code="pt-BR"]')).toBeVisible();
  await expect(picker.locator('[data-language-code="pt"]')).toBeVisible();
  await screenshot(page, "language-picker");
  await page.setViewportSize({ width: 320, height: 740 });
  await accessible(page);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await expect(search).toBeInViewport();
  await expect(picker.locator('[data-language-code="pt-BR"]')).toBeInViewport();
  await screenshot(page, "mobile-language-picker");
  await page.keyboard.press("Escape");
  await page.request.put("/api/settings", { headers, data: { paused: false } });
  const entry = (
    await (await page.request.get("/api/catalog?q=Wildflower")).json()
  ).entries[0];
  await page.goto(`/#library/${entry.key}`);
  await page
    .getByRole("button", { name: "Choose languages", exact: true })
    .click();
  await expect(page.locator("#usual-language-pair")).toContainText(
    "Welsh + Urdu",
  );
  await page.getByLabel("Use my usual languages").uncheck();
  await pickLanguage(page, "video-top", "pt-BR");
  await page.locator("#video-language-support summary").click();
  await expect(page.locator("#video-language-support")).toContainText(
    "Portuguese (Brazil)",
  );
  await page.getByLabel("Use my usual languages").check();
  await page.locator("#create-with-languages").click();
  await expect(
    page.getByRole("button", { name: "Preview", exact: true }),
  ).toBeVisible({ timeout: 15000 });
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await expect(page.locator("#preview-cues")).toContainText("Helo, bawb.");
  await expect(page.locator("#preview-cues")).toContainText(
    "آئیے ایک ساتھ دیکھتے ہیں۔",
  );
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download SRT" }).click();
  const download = await downloaded;
  expectDownloadName(
    download,
    "Wildflower.familysubs-cy-ur.mul.srt",
    browserName,
  );
  expect(readFileSync(await download.path(), "utf8")).toContain(
    "Helo, bawb.\nآئیے ایک ساتھ دیکھتے ہیں۔",
  );
  expect(errors).toEqual([]);
});

test("combine standalone WebVTT and SRT files, swap, check both ends and download", async ({
  page,
  browserName,
}) => {
  await signIn(page);
  const original = await page.locator("#settings-top").inputValue();
  const other = await page.locator("#settings-bottom").inputValue();
  await page.getByRole("button", { name: "Swap languages" }).click();
  await expect(page.locator("#settings-top")).toHaveValue(other);
  await expect(page.locator("#settings-bottom")).toHaveValue(original);
  await page.getByRole("button", { name: "Discard changes" }).click();
  await page.getByRole("button", { name: "Overview", exact: true }).click();
  await page.getByRole("button", { name: "Combine files" }).click();
  const dialog = page.locator("#combine-dialog");
  const top = dialog.getByLabel("Top line", { exact: true });
  const bottom = dialog.getByLabel("Bottom line", { exact: true });
  const submit = dialog.getByRole("button", { name: "Preview subtitles" });
  const track = (line, vtt) => {
    const stamp = (time) =>
      new Date(time * 1000)
        .toISOString()
        .slice(11, 23)
        .replace(".", vtt ? "." : ",");
    const text = Array.from({ length: 123 }, (_, i) =>
      [
        i + 1,
        stamp(i * 4) + " --> " + stamp(i * 4 + 3),
        line + " " + (i + 1),
      ].join("\n"),
    ).join("\n\n");
    return {
      name: vtt ? "Film.ar.vtt" : "Film.en.srt",
      mimeType: "text/plain",
      buffer: Buffer.from((vtt ? "WEBVTT\n\n" : "") + text + "\n"),
    };
  };
  const english = track("Hello", false);
  const arabic = track("مرحبا", true);
  await expect(submit).toBeDisabled();
  await top.setInputFiles(english);
  await bottom.setInputFiles(english);
  await submit.click();
  await expect(dialog.getByRole("alert")).toContainText("same captions");
  await bottom.setInputFiles(arabic);
  await dialog.getByRole("button", { name: "Swap files" }).click();
  await expect(dialog.locator("[data-name]")).toHaveText([
    arabic.name,
    english.name,
  ]);
  await accessible(page);
  await screenshot(page, "combine");
  await page.setViewportSize({ width: 320, height: 740 });
  await expect(dialog).toBeInViewport();
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(
    true,
  );
  await submit.click();
  await expect(page.locator("#preview-count")).toHaveText(
    "1–50 of 123 captions",
  );
  await expect(
    page.locator(".preview-cue").first().locator(".preview-text > span"),
  ).toHaveText(["مرحبا 1", "Hello 1"]);
  await accessible(page);
  await page.getByRole("button", { name: "Last page" }).click();
  await expect(page.locator("#preview-count")).toHaveText(
    "101–123 of 123 captions",
  );
  await expect(page.locator(".preview-cue").last()).toContainText("Hello 123");
  await page.getByRole("button", { name: "First page" }).click();
  await expect(page.locator("#preview-count")).toHaveText(
    "1–50 of 123 captions",
  );
  const pending = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download SRT" }).click();
  const download = await pending;
  expectDownloadName(download, "Film.mul.srt", browserName);
  expect(readFileSync(await download.path(), "utf8")).toContain(
    "مرحبا 123\nHello 123",
  );
  await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await page.getByRole("button", { name: "Combine files" }).click();
  await expect(submit).toBeDisabled();
});

test("assign an unlabelled file, locate a missing line and keep the whole download", async ({
  page,
}) => {
  await signIn(page);
  await page.request.put("/api/settings", { headers, data: { paused: false } });
  const entry = (
    await (await page.request.get("/api/catalog?q=Wildflower")).json()
  ).entries[0];
  await page.goto("/#library/" + entry.key);
  await page
    .getByRole("button", { name: "Choose languages", exact: true })
    .click();
  await expect(page.locator("#language-dialog")).toBeVisible();
  await page.getByLabel("Use my usual languages").uncheck();
  await pickLanguage(page, "video-top", "fr");
  await pickLanguage(page, "video-bottom", "en");
  const source = page.getByLabel("Wildflower.srt");
  await expect(source).toHaveValue("");
  await source.selectOption("fr");
  await page.setViewportSize({ width: 390, height: 845 });
  await accessible(page);
  await screenshot(page, "assign-language");
  await page.locator("#create-with-languages").click();
  const preview = page.getByRole("button", { name: "Preview", exact: true });
  await expect(preview).toBeVisible({ timeout: 15000 });
  await preview.click();
  await expect(page.locator("#preview-cues")).toContainText("Bonjour 1");
  await page
    .getByRole("button", { name: "Check 1 caption", exact: true })
    .click();
  await expect(page.locator(".preview-cue")).toHaveCount(1);
  await expect(page.locator(".cue-issues")).toContainText("One language");
  await accessible(page);
  await screenshot(page, "check-caption");
  const pending = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download SRT" }).click();
  const content = readFileSync(await (await pending).path(), "utf8");
  expect(content).toContain("Bonjour 1");
  expect(content).toContain("Bonjour 65");
  await page
    .getByRole("button", { name: "Show caption 60 in context" })
    .click();
  await expect(page.locator("#preview-count")).toHaveText(
    "51–65 of 65 captions",
  );
  await expect(page.locator(".preview-cue").nth(9)).toBeFocused();
  await expect(page.locator(".preview-cue").nth(8)).toContainText("Bonjour 59");
  await page.keyboard.press("Escape");
  await page
    .getByRole("button", { name: "Choose languages", exact: true })
    .click();
  await expect(source).toHaveValue("fr");
});

test("adjust file timing, swap the files and review the full result on a phone", async ({
  page,
}) => {
  await signIn(page);
  await page.goto("/#overview");
  await page.setViewportSize({ width: 320, height: 740 });
  await page.getByRole("button", { name: "Combine files" }).click();
  const dialog = page.locator("#combine-dialog");
  const top =
    "1\n00:00:01,000 --> 00:00:03,000\nBonjour\n\n2\n00:00:06,000 --> 00:00:08,000\nBonsoir\n";
  const bottom =
    "1\n00:00:02,250 --> 00:00:04,250\nHello\n\n2\n00:00:07,250 --> 00:00:09,250\nGood evening\n\n3\n00:00:10,000 --> 00:00:10,800\nGoodbye\n";
  for (const [name, text] of [
    ["Top line", top],
    ["Bottom line", bottom],
  ]) {
    await dialog.getByLabel(name, { exact: true }).setInputFiles({
      name: name + ".srt",
      mimeType: "text/plain",
      buffer: Buffer.from(text),
    });
  }
  await dialog.getByRole("button", { name: "Preview subtitles" }).click();
  await expect(dialog.getByRole("alert")).toContainText("line up");
  await dialog.locator("#timing summary").click();
  await dialog.getByLabel("Seconds").fill("1.25");
  await dialog.getByRole("button", { name: "Swap files" }).click();
  await expect(dialog.locator("#shift-line")).toHaveValue("bottom-later");
  await accessible(page);
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(
    true,
  );
  await screenshot(page, "timing");
  await dialog.getByRole("button", { name: "Preview subtitles" }).click();
  await expect(page.locator(".preview-cue").first()).toContainText(
    "00:00:02,250",
  );
  await expect(
    page.locator(".preview-cue").first().locator(".preview-text > span"),
  ).toHaveText(["Hello", "Bonjour"]);
  await page
    .getByRole("button", { name: "Check 1 caption", exact: true })
    .click();
  await expect(page.locator(".preview-cue")).toHaveCount(1);
  await expect(page.locator(".preview-cue")).toContainText("Goodbye");
  await page.getByRole("button", { name: "Show all 3 captions" }).click();
  await expect(page.locator(".preview-cue")).toHaveCount(3);
  await page.keyboard.press("Escape");
  await expect(dialog.getByLabel("Seconds")).toHaveValue("1.25");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Combine files" }).click();
  await expect(dialog.locator("#shift-seconds")).toHaveValue("");
});
