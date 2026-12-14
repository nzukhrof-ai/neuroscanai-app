import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { cn } from "@/lib/utils";

import { Alert, AlertDescription, AlertTitle } from "./alert";
import { Button } from "./button";
import { Input } from "./input";
import { Label } from "./label";

afterEach(cleanup);

describe("Button", () => {
  it("is a plain button by default, so it never submits a form by accident", () => {
    render(<Button>Save</Button>);
    expect(screen.getByRole("button", { name: "Save" }).getAttribute("type")).toBe("button");
  });

  it("while loading is disabled and marked busy", () => {
    render(
      <Button type="submit" loading>
        Sign in
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Sign in" });
    expect(button.hasAttribute("disabled")).toBe(true);
    expect(button.getAttribute("aria-busy")).toBe("true");
  });

  it("can render a link with button styles", () => {
    render(
      <Button asChild variant="secondary">
        <a href="/sign-in">Sign in</a>
      </Button>,
    );
    expect(screen.getByRole("link", { name: "Sign in" }).className).toContain("border-border");
  });
});

describe("Alert", () => {
  it("announces errors and warnings at once, other messages politely", () => {
    render(
      <>
        <Alert tone="error">
          <AlertTitle>Sign-in failed</AlertTitle>
          <AlertDescription>Email or password is incorrect.</AlertDescription>
        </Alert>
        <Alert tone="success">Password changed.</Alert>
      </>,
    );
    expect(screen.getByRole("alert").textContent).toContain("Email or password is incorrect.");
    expect(screen.getByRole("status").textContent).toBe("Password changed.");
  });
});

describe("Input and Label", () => {
  it("are linked, so the field has an accessible name", () => {
    render(
      <>
        <Label htmlFor="email">Email</Label>
        <Input id="email" type="email" />
      </>,
    );
    expect(screen.getByLabelText("Email").getAttribute("type")).toBe("email");
  });
});

describe("cn", () => {
  it("keeps the custom 13px size next to a text colour", () => {
    expect(cn("text-13 text-muted", "text-text")).toBe("text-13 text-text");
    expect(cn("text-13", "text-sm")).toBe("text-sm");
  });
});
