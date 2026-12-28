import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { Contract3DPass } from "../components/Motion3D";
import { containsLikelyCardNumber } from "../utils/format";
import type { ProductCatalogEntry } from "../types";

const MOCK_PRODUCT: ProductCatalogEntry = {
  product_id: "hdfc-bank__millennia-credit-card__tc",
  issuer: "HDFC Bank",
  product_name: "HDFC Bank Millennia Credit Card",
  variant: "Millennia",
  version_count: 2,
  has_verified_rules: true,
  verified_rule_count: 24,
  earliest_effective_from: "2025-04-25",
  latest_effective_from: "2026-07-20",
  provenance_kinds: ["live_official_fetch"],
  is_demo_reference: false,
  latest_document_id: "doc_ce5f2a1bfb3f_7acc61",
  latest_report_id: "rep_ce5f2a1bfb3f",
};

function mockCoreFetches() {
  vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = String(input);
    if (url.includes("/api/health")) {
      return Promise.resolve(
        new Response(
          JSON.stringify({
            status: "ok",
            app_name: "CrashLab AI v3",
            version: "0.1.0",
            environment: "development",
            gemini_model_primary: "gemini-helium",
            gemini_model_synthesis: "gemini-4-carbon",
            gemini_api_version: "v1",
            gemini_store_interactions: false,
            gemini_credentials_configured: true,
            allowed_issuer_domains: ["hdfcbank.com", "sbicard.com", "icicibank.com"],
            registry_document_count: 8,
            compiled_report_count: 6,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    }
    if (url.includes("/api/time-machine/products")) {
      return Promise.resolve(
        new Response(JSON.stringify([MOCK_PRODUCT]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }
    return Promise.resolve(
      new Response(JSON.stringify([]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
}

describe("App Shell (Light/Dark Theme + Collapsible Sidebar) & 3D Contract Pass", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.dataset.theme = "dark";
    Object.defineProperty(window, "innerWidth", {
      writable: true,
      configurable: true,
      value: 1440,
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("toggles between dark and light mode, updates data-theme, and persists in localStorage", async () => {
    const user = userEvent.setup();
    mockCoreFetches();

    const { unmount } = render(<App />);

    await waitFor(() => {
      expect(document.documentElement.dataset.theme).toBe("dark");
    });

    const toLightBtn = screen.getByRole("button", { name: /Switch to light mode/i });
    await user.click(toLightBtn);

    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("crashlab_theme")).toBe("light");
    expect(screen.getByRole("button", { name: /Switch to dark mode/i })).toBeInTheDocument();

    // Remounting reads persisted light theme from localStorage
    unmount();
    render(<App />);
    await waitFor(() => {
      expect(document.documentElement.dataset.theme).toBe("light");
    });

    // Switch back to dark mode
    await user.click(screen.getByRole("button", { name: /Switch to dark mode/i }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem("crashlab_theme")).toBe("dark");
  });

  it("collapses and re-opens the left navigation sidebar with aria-expanded and localStorage persistence", async () => {
    const user = userEvent.setup();
    mockCoreFetches();

    render(<App />);

    const toggleBtn = screen.getByRole("button", { name: /Toggle navigation sidebar/i });
    const desktopAside = screen.getByTestId("desktop-sidebar");

    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    expect(desktopAside).toHaveAttribute("data-sidebar-open", "true");
    expect(desktopAside).toHaveAttribute("aria-hidden", "false");

    // Close sidebar
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    expect(desktopAside).toHaveAttribute("data-sidebar-open", "false");
    expect(desktopAside).toHaveAttribute("aria-hidden", "true");
    expect(window.localStorage.getItem("crashlab_sidebar_open")).toBe("false");

    // Re-open sidebar
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    expect(desktopAside).toHaveAttribute("data-sidebar-open", "true");
    expect(desktopAside).toHaveAttribute("aria-hidden", "false");
    expect(window.localStorage.getItem("crashlab_sidebar_open")).toBe("true");
  });

  it("Contract3DPass renders strictly non-identifying public contract metadata with zero card numbers", () => {
    const { container } = render(<Contract3DPass product={MOCK_PRODUCT} />);

    expect(screen.getByTestId("contract-3d-pass")).toBeInTheDocument();
    expect(screen.getByText("HDFC Bank")).toBeInTheDocument();
    expect(screen.getByText("HDFC Bank Millennia Credit Card")).toBeInTheDocument();
    expect(screen.getByText("24 rules")).toBeInTheDocument();
    expect(screen.getByText("2026-07-20")).toBeInTheDocument();
    expect(screen.getByText(/Non-Identifying · Zero PAN \/ CVV \/ Login/i)).toBeInTheDocument();

    const textContent = container.textContent ?? "";
    expect(containsLikelyCardNumber(textContent)).toBe(false);
    expect(textContent).not.toMatch(/\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b/);
    expect(textContent).not.toMatch(/\*{4}\s*\d{4}/);
  });
});
