import { cleanup, render } from "@solidjs/testing-library";
import { afterEach, describe, expect, it } from "vitest";

import { useStudentTheme } from "../../src/routes/student/useStudentTheme";

const Themed = () => {
  useStudentTheme();
  return <div />;
};

const themed = () => document.body.classList.contains("student-theme");

describe("useStudentTheme", () => {
  afterEach(cleanup);

  it("themes the body, where portals render, only while a student page is mounted", () => {
    const { unmount } = render(() => <Themed />);
    expect(themed()).toBe(true);
    unmount();
    expect(themed()).toBe(false);
  });

  it("keeps the theme when the next page mounts before the previous one is disposed", () => {
    const first = render(() => <Themed />);
    const second = render(() => <Themed />);
    first.unmount();
    expect(themed()).toBe(true);
    second.unmount();
    expect(themed()).toBe(false);
  });
});
