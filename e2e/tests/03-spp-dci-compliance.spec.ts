// OpenSPP DCI Compliance: end-to-end test suite
//
// What this tests:
//   01 - Logs in as admin, installs the spp_dci_compliance module via the Apps menu,
//        and waits for the DCI security-warning systray item to confirm installation
//   02 - Reloads the backend and confirms the webclient renders cleanly (navbar visible,
//        no uncaught page error, no client error dialog) and that the DCI
//        security-warning systray item shows a badge of 3, naming the three insecure
//        dci.* settings the module's post-install hook turns on (unsigned requests,
//        HTTP callbacks, internal callback IPs)
//   03 - Turns dci.allow_unsigned_requests back off in the System Parameters list,
//        reloads, and confirms the badge drops to 2 and that setting is no longer
//        listed in the dropdown
//
// The systray component runs for every backend user on every page load, so it is the
// one place a broken frontend service lookup (useService on a service Odoo 19 removed)
// takes the whole webclient down. Nothing else in CI mounts it (module tests run
// without a browser), which is why this spec exists.
//
// All tests run in order and share a single browser session (test.describe.serial).
// Because spp_dci_compliance persists insecure dci.* test settings and grants
// base.public_user registry viewer access, this spec is skipped by default (including
// in Compose e2e-runner) unless E2E_DCI_COMPLIANCE_DISPOSABLE_DB=true is explicitly set
// against a disposable database.

import {test, expect, Page} from "@playwright/test";
import {resetStack} from "./helpers";

const DCI_DISPOSABLE_DB_ENV = "E2E_DCI_COMPLIANCE_DISPOSABLE_DB";
const CI_RESET_ODOO_URL = "http://localhost:8069";
const ALLOW_DCI_COMPLIANCE_E2E = process.env[DCI_DISPOSABLE_DB_ENV] === "true";
const SKIP_REASON =
  `Skipped by default: spp_dci_compliance enables insecure dci.* settings in the target database. ` +
  `For local opt-in against a disposable database, set ${DCI_DISPOSABLE_DB_ENV}=true, ` +
  `E2E_SKIP_STACK_RESET=true, and an explicit disposable ODOO_URL.`;

const MODULE_CARD_NAME = "OpenSPP DCI Compliance Tests";
const SYSTRAY_ITEM = ".o_dci_security_warning";
// Odoo's error service renders every uncaught client error into one of these.
const ERROR_DIALOG =
  ".o_error_dialog, .modal:has-text('Odoo Client Error'), .modal:has-text('Odoo Error')";

function assertDisposableTargetAllowed() {
  if (!ALLOW_DCI_COMPLIANCE_E2E) {
    throw new Error(SKIP_REASON);
  }

  const rawUrl = process.env.ODOO_URL?.trim();
  if (process.env.E2E_SKIP_STACK_RESET === "true") {
    if (!rawUrl) {
      throw new Error(
        "Refusing to run with E2E_SKIP_STACK_RESET=true without an explicit disposable ODOO_URL."
      );
    }
    let parsed: URL;
    try {
      parsed = new URL(rawUrl);
    } catch {
      throw new Error(
        "Refusing to run with an invalid ODOO_URL when E2E_SKIP_STACK_RESET=true."
      );
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      throw new Error(
        "Refusing to run with an unsupported ODOO_URL protocol (must be http:// or https://) when E2E_SKIP_STACK_RESET=true."
      );
    }
    return;
  }

  if (process.env.GITHUB_ACTIONS === "true" && rawUrl === CI_RESET_ODOO_URL) {
    return;
  }

  throw new Error(
    `Refusing to reset the Docker stack outside the dedicated GitHub Actions job ` +
      `(GITHUB_ACTIONS=true with ODOO_URL=${CI_RESET_ODOO_URL}). ` +
      `For local opt-in against a disposable instance, set E2E_SKIP_STACK_RESET=true ` +
      `and an explicit http:// or https:// ODOO_URL.`
  );
}

async function login(page: Page) {
  await page.goto("/web/login");
  await page.getByRole("textbox", {name: "Email"}).fill("admin");
  await page.getByRole("textbox", {name: "Password"}).fill("admin");
  await page.getByRole("button", {name: "Log in"}).click();
  await expect(page.locator(".o_main_navbar")).toBeVisible({timeout: 30_000});
}

async function installApp(page: Page, technicalName: string) {
  console.log("✅ Clicking Apps menuitem");
  await page.getByRole("menuitem", {name: "Apps"}).click();
  await page.waitForLoadState("domcontentloaded");
  console.log("✅ Apps page loaded");

  // Remove the preset Apps filter chip; spp_dci_compliance is not flagged as an
  // application, so the default filter would hide it.
  await page.getByRole("button", {name: "Remove"}).click();
  await page.waitForLoadState("domcontentloaded");
  console.log("✅ Filter cleared, page settled");

  // Search by technical module name
  await page.getByRole("searchbox", {name: "Search..."}).fill(technicalName);
  await page.getByRole("searchbox", {name: "Search..."}).press("Enter");
  await page.waitForLoadState("domcontentloaded");
  console.log("✅ Search done, looking for module card and Activate button");

  const moduleCard = page.locator(".o_kanban_record", {
    hasText: MODULE_CARD_NAME,
  });
  await expect(moduleCard).toBeVisible({timeout: 15_000});

  const installBtn = moduleCard.getByRole("button", {name: "Activate"});
  await expect(installBtn).toBeVisible({timeout: 15_000});
  await expect(page.locator(SYSTRAY_ITEM)).toHaveCount(0);
  await installBtn.click();

  // Wait for installation to finish on the server, run the post-install hook, and
  // reload the webclient with the new spp_dci_compliance systray bundle. Never
  // swallow timeouts or rely on generic navbar elements that are already visible on
  // the Apps screen before installation finishes.
  console.log("✅ Waiting for spp_dci_compliance installation to complete");
  const systrayItem = page.locator(SYSTRAY_ITEM);
  await expect(systrayItem).toBeVisible({timeout: 300_000});
  await expect(systrayItem.locator(".badge")).toHaveText("3", {timeout: 30_000});
  await expect(page.locator(ERROR_DIALOG)).toHaveCount(0);
  console.log("✅ Installation complete: DCI security warning systray is visible");
}

async function reloadBackend(page: Page) {
  await page.goto("/odoo");
  await page.waitForLoadState("domcontentloaded");
  await expect(page.locator(".o_main_navbar")).toBeVisible({timeout: 60_000});
}

test.describe.serial("OpenSPP DCI Compliance", () => {
  test.skip(!ALLOW_DCI_COMPLIANCE_E2E, SKIP_REASON);

  let page: Page;
  // Uncaught errors thrown while the webclient mounts. A component whose setup()
  // throws (#450) never reaches an error dialog: the OWL root dies first and the
  // page stays blank, so this is the assertion that encodes that failure mode.
  const pageErrors: string[] = [];

  test.beforeAll(async ({browser}) => {
    assertDisposableTargetAllowed();
    await resetStack();
    page = await browser.newPage();
    page.on("pageerror", (error) => pageErrors.push(error.message));
  });

  test.afterAll(async () => {
    // page is only assigned after resetStack() succeeds: guard so a beforeAll
    // failure/timeout reports its own real error instead of this masking it.
    if (!page) return;
    await page.close();
  });

  test.afterEach(async ({}, testInfo) => {
    if (!page) return;
    if (testInfo.status !== testInfo.expectedStatus && !process.env.CI) {
      console.log(
        `❌ "${testInfo.title}" failed, pausing for investigation (set CI=1 to skip)`
      );
      await page.pause();
    }
  });

  test("01 - login and install DCI Compliance", async () => {
    await login(page);
    await installApp(page, "spp_dci_compliance");
    expect(pageErrors).toEqual([]);
    await page.screenshot({path: "reports/dci-post-install.png", fullPage: false});
  });

  test("02 - webclient renders and the systray item lists the enabled settings", async () => {
    await reloadBackend(page);

    // A broken service lookup in the component's setup() would surface here as a
    // client error dialog and a webclient that never mounts.
    await expect(page.locator(ERROR_DIALOG)).toHaveCount(0);
    await expect(page.locator(".o_main_navbar .o_menu_systray")).toBeVisible();

    // The module's post-install hook enables three insecure settings on purpose (it is
    // a compliance test harness), so a fresh install must show all three.
    const systrayItem = page.locator(SYSTRAY_ITEM);
    await expect(systrayItem).toBeVisible({timeout: 30_000});
    await expect(systrayItem.locator(".badge")).toHaveText("3");

    await systrayItem.click();
    await expect(page.getByText("Not safe for production!")).toBeVisible();
    await expect(page.getByText("Allow Unsigned Requests")).toBeVisible();
    await expect(page.getByText("Allow HTTP Callbacks")).toBeVisible();
    await expect(page.getByText("Allow Internal Callback IPs")).toBeVisible();
    await expect(page.getByText("Bypass Bearer Authentication")).toHaveCount(0);
    await expect(page.locator(ERROR_DIALOG)).toHaveCount(0);
    expect(pageErrors).toEqual([]);

    await page.screenshot({
      path: "reports/dci-systray-three-warnings.png",
      fullPage: false,
    });
    await page.keyboard.press("Escape");
  });

  test("03 - turning a setting off removes it from the systray item", async () => {
    // The System Parameters action is opened by its XML id; the Technical menu that
    // normally leads to it needs developer mode, the action itself does not.
    await page.goto("/odoo/action-base.ir_config_list_action");
    await page.waitForLoadState("domcontentloaded");
    const search = page.getByRole("searchbox", {name: "Search..."});
    await expect(search).toBeVisible({timeout: 30_000});
    await search.fill("dci.allow_unsigned_requests");
    await search.press("Enter");
    await page.waitForLoadState("domcontentloaded");

    // The list is editable in place: clicking the Value cell turns it into a text
    // field (a textarea, since ir.config_parameter.value is a Text field). Odoo puts
    // the field name on the cell, which is the stable handle.
    const row = page.getByRole("row", {name: /dci\.allow_unsigned_requests/});
    const valueCell = row.locator("td[name='value']");
    await valueCell.click();
    const valueField = valueCell.getByRole("textbox");
    await expect(valueField).toBeVisible({timeout: 15_000});
    await valueField.fill("false");
    await page.getByRole("button", {name: "Save", exact: true}).click();
    await expect(valueCell).toHaveText("false");
    console.log("✅ dci.allow_unsigned_requests = false saved");

    await reloadBackend(page);

    await expect(page.locator(ERROR_DIALOG)).toHaveCount(0);
    const systrayItem = page.locator(SYSTRAY_ITEM);
    await expect(systrayItem).toBeVisible({timeout: 30_000});
    await expect(systrayItem.locator(".badge")).toHaveText("2");

    await systrayItem.click();
    await expect(page.getByText("Allow HTTP Callbacks")).toBeVisible();
    await expect(page.getByText("Allow Internal Callback IPs")).toBeVisible();
    await expect(page.getByText("Allow Unsigned Requests")).toHaveCount(0);
    expect(pageErrors).toEqual([]);

    await page.screenshot({
      path: "reports/dci-systray-two-warnings.png",
      fullPage: false,
    });
  });
});
