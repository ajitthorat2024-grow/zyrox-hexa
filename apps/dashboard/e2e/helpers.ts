import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

type Scenario = "empty" | "error" | "conflict";

/** Start already signed in to the mock backend. */
export async function signedIn(page: Page, options: { as?: string; scenario?: Scenario } = {}) {
  await page.addInitScript(
    ([email, scenario]) => {
      if (sessionStorage.getItem("e2e-ready")) return;
      sessionStorage.setItem("e2e-ready", "1");
      localStorage.setItem("zyrox_mock_user", email!);
      if (scenario) localStorage.setItem("zyrox_mock_scenario", scenario);
    },
    [`${options.as ?? "neha"}@acme-retail.example`, options.scenario ?? ""] as const,
  );
}

export const region = (page: Page, name: string) => page.getByRole("region", { name });

export async function expectNoSeriousAxeIssues(page: Page) {
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map(
      (v) =>
        `${v.id}: ${v.nodes
          .slice(0, 4)
          .map((n) => n.target.join(" "))
          .join(", ")}`,
    );
  expect(serious).toEqual([]);
}
