import { readFileSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

const SHOTS = process.env.SCREENSHOTS;
const ANSWER =
  "I would compare precision and recall because the costs differ. For example, in fraud detection a missed case " +
  "costs more, so the trade-off depends on the threshold.";

const shot = async (page: Page, name: string) => {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
};

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((item) => `${item.id}: ${item.nodes.map((node) => node.target).join(", ")}`)).toEqual([]);
}

/** Fail on anything unexpected in the console, such as a broken request or a React warning. */
function watchConsole(page: Page) {
  const problems: string[] = [];
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  page.on("pageerror", (error) => problems.push(error.message));
  return problems;
}

async function setUp(page: Page, mode: "By voice" | "By typing") {
  await page.goto("/new");
  await page.getByLabel("Your name").fill("Asha Rao");
  await page.getByLabel("Target role").fill("Machine Learning Engineer");
  await page.getByLabel("Machine learning", { exact: true }).check();
  await page.getByRole("button", { name: "Model evaluation" }).click();
  await page.getByLabel("Length").selectOption("10");
  await page.getByLabel(mode).check();
}

async function start(page: Page) {
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Your interview is ready" })).toBeVisible();
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Start interview" }).click();
  await expect(page.getByText("Question 1", { exact: false })).toBeVisible();
}

const status = (page: Page) => page.getByRole("status").first();

test("spoken interview, hands-free, through to the PDF report", async ({ page, context }) => {
  const problems = watchConsole(page);
  await page.goto("/");
  await expectAccessible(page);
  await shot(page, "1-home");

  const printer = await context.newPage();
  await printer.setContent("<h1>Asha Rao</h1><p>Skills: PyTorch, Airflow. Built a churn model for 2 million users and deployed it.</p>");
  const resume = await printer.pdf();
  await printer.close();

  await setUp(page, "By voice");
  await page.getByLabel("Resume (optional)").setInputFiles({ name: "asha.pdf", mimeType: "application/pdf", buffer: resume });
  await expect(page.getByText("Read 1 page from asha.pdf.")).toBeVisible();
  await page.getByLabel("Job description (optional)").fill("We need someone who can evaluate and deploy models.");
  await expectAccessible(page);
  await shot(page, "2-setup");

  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Your interview is ready" })).toBeVisible();
  await page.getByRole("button", { name: "Check microphone" }).click();
  await expect(page.getByText("Your microphone works.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start interview" })).toBeDisabled();
  await page.getByRole("checkbox").check();
  await expectAccessible(page);
  await shot(page, "3-prepare");
  await page.getByRole("button", { name: "Start interview" }).click();

  // Nothing is clicked from here to the second question.
  await expect(status(page)).toHaveText("Interviewer is speaking");
  await shot(page, "4-speaking");
  await expect(status(page)).toHaveText("Recording: listening to you");
  await expect(page.getByText("This is a demo transcript", { exact: false })).toBeVisible();
  await shot(page, "5-listening");
  await expect(page.getByText(/Finishing in \d/)).toBeVisible();
  await expect(page.getByLabel(/Check your answer/)).toBeVisible();
  await expect(page.getByText(/Sending in \d/)).toBeVisible();
  await shot(page, "6-review");
  await expect(page.getByText("Question 2", { exact: false })).toBeVisible();

  // The second answer is finished by hand and corrected.
  await expect(status(page)).toHaveText("Recording: listening to you");
  await page.waitForTimeout(1500);
  await page.getByRole("button", { name: "Finish answer" }).click();
  await page.getByLabel(/Check your answer/).fill(ANSWER);
  await expect(page.getByText(/Sending in/)).toBeHidden();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Send answer" }).click();
  await expect(page.getByText("Question 3", { exact: false })).toBeVisible();

  await page.getByRole("button", { name: "End interview" }).click();
  await expectAccessible(page);
  await page.getByRole("dialog").getByRole("button", { name: "End interview" }).click();
  await expect(page.getByRole("heading", { name: "Interview complete" })).toBeVisible();
  await expect(page.getByText("You ended the interview early.")).toBeVisible();
  await page.getByRole("link", { name: "See your report" }).click();

  await expect(page.getByRole("heading", { name: "Asha Rao" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Topic by topic" })).toBeVisible();
  await page.locator("summary").first().click();
  await expect(page.getByText(/You said:/).first()).toBeVisible();
  await expectAccessible(page);
  await shot(page, "7-report");
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download PDF" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^interview-report-asha-rao-.*\.pdf$/);
  const path = SHOTS ? `${SHOTS}/report.pdf` : await file.path();
  if (SHOTS) await file.saveAs(path);
  expect(readFileSync(path).subarray(0, 5).toString()).toBe("%PDF-");
  expect(problems).toEqual([]);
});

test("typed interview to the end, surviving a reload, then deleted", async ({ page }) => {
  const problems = watchConsole(page);
  await setUp(page, "By typing");
  await start(page);
  await page.getByLabel("Type your answer").fill("I study statistics and build small models.");
  await page.getByRole("button", { name: "Send answer" }).click();
  await expect(page.getByText("Question 2", { exact: false })).toBeVisible();
  const question = await page.getByRole("heading", { level: 1 }).textContent();

  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(question ?? "");
  await page.getByText("Earlier answers (1)").click();
  await expect(page.getByText("I study statistics and build small models.")).toBeVisible();
  await shot(page, "8-typing");

  const complete = page.getByRole("heading", { name: "Interview complete" });
  const answer = page.getByLabel("Type your answer");
  for (let turn = 2; turn < 30 && !(await complete.isVisible()); turn++) {
    await answer.fill(ANSWER);
    await page.keyboard.press("Control+Enter");
    await expect(page.getByText(`Question ${turn + 1}`, { exact: false }).or(complete)).toBeVisible();
    if (!(await complete.isVisible())) await expect(answer.or(complete)).toBeVisible();
  }
  await expect(complete).toBeVisible();
  await expect(page.getByText("The interviewer covered every planned topic.")).toBeVisible();

  await page.getByRole("link", { name: "History" }).click();
  await expect(page.getByText(/\d\.\d of 5/)).toBeVisible();
  await expectAccessible(page);
  await shot(page, "9-history");
  await page.getByRole("button", { name: /^Delete the/ }).click();
  await page.getByRole("button", { name: "Delete interview" }).click();
  await expect(page.getByText("Interviews you create in this browser appear here", { exact: false })).toBeVisible();
  expect(problems).toEqual([]);
});

test("a blocked microphone falls back to typing", async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException("Blocked", "NotAllowedError"));
  });
  await setUp(page, "By voice");
  await start(page);
  await expect(page.getByText("Microphone access is blocked.", { exact: false })).toBeVisible();
  await page.getByLabel("Type your answer").fill("Typed instead");
  await page.getByRole("button", { name: "Send answer" }).click();
  await expect(page.getByText("Question 2", { exact: false })).toBeVisible();
});

test("missing details are pointed out before anything is sent", async ({ page }) => {
  await page.goto("/new");
  await page.getByLabel("Custom", { exact: true }).check();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(page.getByText("Enter your name.")).toBeVisible();
  await expect(page.getByLabel("Your name")).toBeFocused();
  await expect(page.getByText("Add at least one subject", { exact: false })).toBeVisible();
  await expectAccessible(page);
});

test.describe("on a phone, in the dark", () => {
  test.use({ viewport: { width: 390, height: 844 }, colorScheme: "dark", hasTouch: true });

  test("every screen fits and stays readable", async ({ page }) => {
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    await page.goto("/");
    expect(await fits()).toBe(true);
    await expectAccessible(page);
    await shot(page, "m1-home");
    await setUp(page, "By voice");
    expect(await fits()).toBe(true);
    await expectAccessible(page);
    await start(page);
    await expect(status(page)).toHaveText("Recording: listening to you");
    await expect(page.getByText("This is a demo transcript", { exact: false })).toBeVisible();
    expect(await fits()).toBe(true);
    await expectAccessible(page);
    await shot(page, "m2-listening");
    await expect(page.getByLabel(/Check your answer/)).toBeVisible();
    await page.getByLabel(/Check your answer/).fill(ANSWER);
    await shot(page, "m3-review");
    await page.getByRole("button", { name: "Send answer" }).click();
    await expect(page.getByText("Question 2", { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "Type instead" }).click();
    await page.getByLabel("Type your answer").fill(ANSWER);
    await page.getByRole("button", { name: "Send answer" }).click();
    await expect(page.getByText("Question 3", { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "End interview" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "End interview" }).click();
    await page.getByRole("link", { name: "See your report" }).click();
    await expect(page.getByRole("heading", { name: "Topic by topic" })).toBeVisible();
    expect(await fits()).toBe(true);
    await expectAccessible(page);
    await shot(page, "m4-report");
  });
});
