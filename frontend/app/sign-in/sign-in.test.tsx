import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextRequest } from "next/server";
import { proxy } from "../../proxy";
import { safeNext } from "./safe-next";
import SignInClient from "./sign-in-client";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it("accepts only plain paths on this site as the next page", () => {
  expect(safeNext("/goals")).toBe("/goals");
  expect(safeNext("/committee/abc-1")).toBe("/committee/abc-1");
  for (const bad of ["//evil.test", "https://evil.test", "/\\evil.test", "/a?b", undefined, ["/a"]])
    expect(safeNext(bad)).toBe("/");
});

it("sends visitors without a session to sign in, only on a server", () => {
  const visit = (cookie?: string) =>
    proxy(
      new NextRequest("http://web:3000/goals", {
        headers: cookie ? { cookie } : {},
      }),
    ).headers.get("location");
  expect(visit()).toBeNull();
  vi.stubEnv("COMPOUNDOS_PUBLIC_ORIGIN", "https://app.example.test");
  expect(visit()).toBe(
    "https://app.example.test/sign-in?next=%2Fgoals",
  );
  expect(visit("compoundos_session=x")).toBeNull();
});

it("sends the key as a header and explains a wrong key", async () => {
  const calls = vi.fn(async () => Response.json({}, { status: 401 }));
  vi.stubGlobal("fetch", calls);
  render(<SignInClient next="/goals" />);
  await userEvent.type(screen.getByLabelText("Owner key"), " wrong ");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "That key is not valid.",
  );
  expect(calls).toHaveBeenCalledWith("/api/auth/session", {
    method: "POST",
    headers: { "X-API-Key": "wrong" },
  });
});
