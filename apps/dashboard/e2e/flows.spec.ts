import { expect, test } from "@playwright/test";

import { region, signedIn } from "./helpers";

test("overview: range lives in the URL and the chart has a table", async ({ page }) => {
  await signedIn(page);
  await page.goto("/");
  await expect(page.getByText("5,124")).toBeVisible();
  await page.getByRole("button", { name: "7 days" }).click();
  await expect(page).toHaveURL(/range=7d/);
  await expect(page.getByText("34,880")).toBeVisible();
  await page.getByRole("button", { name: "11:00, 870 messages" }).hover();
  await expect(page.getByText("11:00 · 870 messages")).toBeVisible();
  await page.getByText("Show as table").click();
  await expect(page.getByRole("cell", { name: "11:00" })).toBeVisible();
});

test("inbox: selection is in the URL, and a topic correction updates in place", async ({
  page,
}) => {
  await signedIn(page);
  await page.goto("/inbox");
  const priya = region(page, "Emails").getByRole("button", { name: /Priya Iyer/ });
  await priya.click();
  await expect(page).toHaveURL(/msg=e2/);
  await page.goBack();
  await expect(page).not.toHaveURL(/msg=/);
  await priya.click();
  await expect(page.getByRole("heading", { name: "Where is my order?" })).toBeVisible();

  await page.getByRole("button", { name: "Change topic" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Topic").selectOption("Billing");
  await expect(dialog.getByRole("button", { name: "Save correction" })).toBeDisabled();
  await dialog.getByLabel(/Why is it wrong/).fill("Asks about a charge");
  await dialog.getByRole("button", { name: "Save correction" }).click();
  await expect(priya).toContainText("Billing");
  await expect(page.getByText("Checked by a person")).toBeVisible();
});

test("inbox: / focuses the search, which filters the list", async ({ page }) => {
  await signedIn(page);
  await page.goto("/");
  await expect(page.getByText("5,124")).toBeVisible();
  await page.keyboard.press("/");
  await expect(page.getByLabel("Search", { exact: true })).toBeFocused();
  await page.keyboard.type("refund");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/inbox\?q=refund/);
  await expect(region(page, "Emails")).toContainText("Rahul Mehta");
  await expect(region(page, "Emails")).not.toContainText("Priya Iyer");
});

test("approvals: J, K and A work from the keyboard", async ({ page }) => {
  await signedIn(page);
  await page.goto("/approvals");
  const message = region(page, "Selected message");
  await expect(message).toContainText("Refund for TV order #8812");
  await page.keyboard.press("j");
  await expect(message).toContainText("Third time asking");
  await page.keyboard.press("k");
  await expect(message).toContainText("Refund for TV order #8812");
  await expect(message).toContainText("AI draft reply");
  await page.keyboard.press("a");
  await expect(page.getByText("Approved and sent")).toBeVisible();
  await expect(region(page, "Queue")).not.toContainText("Vikram Rao");
  await expect(message).toContainText("Third time asking");
  await expect(page.getByText("13 waiting")).toBeVisible();
});

test("approvals: E edits, and an invented fact blocks sending", async ({ page }) => {
  await signedIn(page);
  await page.goto("/approvals");
  const message = region(page, "Selected message");
  await expect(message).toContainText("AI draft reply");
  await page.keyboard.press("e");
  const editor = page.getByLabel("Edit draft reply");
  await expect(editor).toBeFocused();
  await editor.fill("Hi Vikram, we will refund ₹99,999 on 15 Dec.");
  await page.getByRole("button", { name: "Approve and send" }).click();
  await expect(message.getByRole("alert")).toContainText("₹99,999");
  await expect(message.getByRole("alert")).toContainText("15 Dec");
  await expect(editor).toHaveValue(/99,999/);
  await expect(region(page, "Queue")).toContainText("Vikram Rao");
});

test("approvals: R asks for a reason before rejecting", async ({ page }) => {
  await signedIn(page);
  await page.goto("/approvals");
  await expect(region(page, "Selected message")).toContainText("AI draft reply");
  await page.keyboard.press("r");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Reject draft" })).toBeDisabled();
  await dialog.getByLabel(/Why/).fill("Needs a manager");
  await dialog.getByRole("button", { name: "Reject draft" }).click();
  await expect(region(page, "Queue")).not.toContainText("Vikram Rao");
});

test("approvals: a refused action is rolled back and explained", async ({ page }) => {
  await signedIn(page, { scenario: "conflict" });
  await page.goto("/approvals");
  await page.getByRole("button", { name: "Approve and send" }).click();
  await expect(page.getByText("Already handled by Rahul Verma")).toBeVisible();
  await expect(region(page, "Queue")).toContainText("Vikram Rao");
});

test("spam: release works, blocking asks first, a virus cannot be released", async ({ page }) => {
  await signedIn(page);
  await page.goto("/spam");
  const virus = page.getByRole("row", { name: /anita\.p@mail\.example\.test/ });
  await expect(virus.getByRole("button", { name: "Block sender" })).toBeVisible();
  await expect(virus.getByRole("button", { name: /release/ })).toHaveCount(0);

  await page
    .getByRole("row", { name: /karan\.s/ })
    .getByRole("button", { name: /release/ })
    .click();
  await expect(page.getByRole("row", { name: /karan\.s/ })).toHaveCount(0);

  await page
    .getByRole("row", { name: /win-prize/ })
    .getByRole("button", { name: "Block sender" })
    .click();
  await page.getByRole("dialog").getByRole("button", { name: "Block sender" }).click();
  await expect(page.getByRole("row", { name: /win-prize/ })).toHaveCount(0);

  await page.getByRole("button", { name: "Phishing link" }).click();
  await expect(page).toHaveURL(/reason=phishing/);
  await expect(page.locator("tbody tr")).toHaveCount(1);
});

test("chats: take over, reply, then hand back to the AI", async ({ page }) => {
  await signedIn(page);
  await page.goto("/chats?c=c2");
  const reply = page.getByRole("textbox", { name: "Message" });
  await expect(reply).toBeDisabled();
  await page.getByRole("button", { name: "Take over chat" }).click();
  await expect(reply).toBeEnabled();
  await reply.fill("Hi Sofia, this is Neha.");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("list", { name: "Messages" })).toContainText("this is Neha");
  await page.getByRole("button", { name: "Hand back to AI" }).click();
  await expect(page.getByRole("button", { name: "Take over chat" })).toBeVisible();
});

test("chats: a chat another agent holds cannot be taken", async ({ page }) => {
  await signedIn(page, { scenario: "conflict" });
  await page.goto("/chats?c=c2");
  await page.getByRole("button", { name: "Take over chat" }).click();
  await expect(page.getByText("Already handled by Rahul Verma")).toBeVisible();
});

test("audit: rows open their trace, filters work and CSV downloads", async ({ page }) => {
  await signedIn(page);
  await page.goto("/audit");
  await page.getByRole("button", { name: /Show trace for Aisha Khan/ }).click();
  await expect(page).toHaveURL(/trace=tr_8f2177/);
  await expect(page.getByText("legal words always need approval")).toBeVisible();
  await page.getByLabel("Channel").selectOption("chat");
  await expect(page.locator("tbody tr")).toHaveCount(2);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export CSV" }).click();
  expect((await download).suggestedFilename()).toMatch(/^zyrox-audit-.*\.csv$/);
});

test("knowledge: approve a document; a retired one never answers", async ({ page }) => {
  await signedIn(page);
  await page.goto("/knowledge");
  const offer = page.getByRole("row", { name: /Winter offers/ });
  await offer.getByRole("button", { name: "Approve" }).click();
  await expect(offer).toContainText("Approved");

  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText(/Source: Returns policy v6/)).toBeVisible();

  const returns = page.getByRole("row", { name: /Returns policy/ });
  await returns.getByRole("button", { name: "Retire" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Retire" }).click();
  await expect(returns).toContainText("Retired");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("No approved answer found")).toBeVisible();
});

test("knowledge: an uploaded file appears and waits to be read", async ({ page }) => {
  await signedIn(page);
  await page.goto("/knowledge");
  await page.getByLabel("Choose file").setInputFiles({
    name: "Warranty.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("sample"),
  });
  await expect(page.getByRole("row", { name: /Warranty/ })).toContainText("Being read");
});

test("connectors: a writable database user is rejected; disconnect asks first", async ({
  page,
}) => {
  await signedIn(page);
  await page.goto("/connectors");
  await page.getByRole("button", { name: "Connect MySQL" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Host", { exact: true }).fill("db.example");
  await dialog.getByLabel("Port", { exact: true }).fill("3306");
  await dialog.getByLabel("Database name").fill("shop");
  await dialog.getByLabel("Read-only user").fill("admin");
  await dialog.getByLabel(/Password/).fill("sample");
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText("can write to your database");
  await expect(dialog.getByRole("button", { name: "Connect", exact: true })).toBeDisabled();
  await dialog.getByLabel("Read-only user").fill("zyrox_ro");
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await dialog.getByRole("button", { name: "Connect", exact: true }).click();

  await page.getByRole("button", { name: "Manage MySQL" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByRole("dialog")).toContainText("Disconnect MySQL?");
  await page.getByRole("dialog").getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByRole("button", { name: "Connect MySQL" })).toBeVisible();
});

test("settings: resuming sends and loosening a rule both need confirmation", async ({ page }) => {
  await signedIn(page);
  await page.goto("/settings");
  const kill = page.getByRole("switch", { name: "Pause all auto-replies" });
  await kill.click();
  await expect(kill).toBeChecked();
  await kill.click();
  await page.getByRole("dialog").getByRole("button", { name: "Turn on" }).click();
  await expect(kill).not.toBeChecked();

  await page
    .getByRole("group", { name: "Delivery issue mode" })
    .getByRole("button", { name: "Auto-send" })
    .click();
  await page.getByRole("dialog").getByRole("button", { name: "Turn on auto-send" }).click();
  await expect(page.getByText("waiting for a second admin")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve change" })).toBeDisabled();
});

test("roles: a reviewer cannot approve, release spam or change settings", async ({ page }) => {
  await signedIn(page, { as: "priya" });
  await page.goto("/approvals");
  await expect(region(page, "Selected message")).toContainText("can read this queue but not act");
  await page.goto("/spam");
  await expect(page.getByText(/^win-prize@/)).toBeVisible();
  await expect(page.getByRole("button", { name: /release|Block sender/ })).toHaveCount(0);
  await page.goto("/settings");
  await expect(page.getByRole("switch", { name: "Pause all auto-replies" })).toBeDisabled();
  await page.goto("/audit");
  await expect(page.getByText("Only admins and supervisors")).toBeVisible();
});

test("every stopped message links to its trace", async ({ page }) => {
  await signedIn(page);
  await page.goto("/approvals");
  await region(page, "Selected message").getByRole("link", { name: "See full trace" }).click();
  await expect(page.getByText("Stopped for a person")).toBeVisible();
  await page
    .getByRole("navigation", { name: "Main menu" })
    .getByRole("link", { name: /Spam/ })
    .click();
  await page.getByRole("link", { name: /^Trace for mail from win-prize@/ }).click();
  await expect(page.getByText("Stopped before the AI")).toBeVisible();
});

test("settings: changing a limit asks first, and loosening waits for a second admin", async ({
  page,
}) => {
  await signedIn(page);
  await page.goto("/settings");
  await page.getByRole("button", { name: "Edit limits for Refund" }).click();
  await page
    .getByRole("dialog")
    .getByLabel(/Largest amount/)
    .fill("9000");
  await page.getByRole("dialog").getByRole("button", { name: "Save limits" }).click();
  await expect(page.getByRole("dialog")).toContainText("Change the limits for Refund?");
  await expect(page.getByText("waiting for a second admin")).toHaveCount(0);
  await page.getByRole("dialog").getByRole("button", { name: "Change limits" }).click();
  await expect(page.getByText("waiting for a second admin")).toBeVisible();
});

test("inbox: Needs you filters the list and shows the summary and a draft that is never sent", async ({
  page,
}) => {
  await signedIn(page);
  await page.goto("/inbox");
  await page.getByRole("button", { name: "Needs you" }).click();
  await expect(page).toHaveURL(/show=needs_you/);
  await expect(region(page, "Emails")).toContainText("Deepak Nair");
  await expect(region(page, "Emails")).not.toContainText("Priya Iyer");
  const assist = page.getByTestId("assist");
  await expect(assist).toContainText("Why it matters");
  await expect(assist).toContainText("a draft, never sent");
});

test("digest: says how many emails need you today", async ({ page }) => {
  await signedIn(page);
  await page.goto("/digest");
  await expect(page.getByTestId("digest-headline")).toHaveText("1 email needs you today");
});

test("ai health: admins see the Ops numbers and recent calls on the Ops tab; a reviewer sees no menu entry", async ({
  page,
}) => {
  await signedIn(page);
  await page.goto("/ai-health");
  await page.getByRole("tab", { name: "3 · AI & ML Ops" }).click();
  await expect(page.getByText("Settled without a person")).toBeVisible();
  await expect(page.getByTestId("ops-tile-settled")).toContainText("84%");
  await expect(page.getByTestId("ops-tile-settled")).toContainText("On target");
  await expect(page.getByTestId("ops-tile-p95")).toContainText("Close to limit");
  await expect(region(page, "Recent model calls")).toContainText("classify v4");
  await expect(page.getByRole("link", { name: "AI Health" })).toBeVisible();
});

test("ai health: a reviewer has no menu entry and the page says it is for admins", async ({
  page,
}) => {
  await signedIn(page, { as: "priya" });
  await page.goto("/ai-health");
  await expect(page.getByText("Only admins can see this page")).toBeVisible();
  await expect(page.getByRole("link", { name: "AI Health" })).toHaveCount(0);
});
