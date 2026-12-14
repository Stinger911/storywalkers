import { fireEvent, render, screen, waitFor } from "@solidjs/testing-library";
import type { JSX } from "solid-js";
import { vi } from "vitest";

import { I18nProvider } from "../../src/lib/i18n";
import { ThemeProvider } from "../../src/lib/theme";
import { Login, Register } from "../../src/routes/Login";

const {
  authMock,
  createUserWithEmailAndPasswordMock,
  fetchSignInMethodsForEmailMock,
  sendPasswordResetEmailMock,
  sendSignInLinkToEmailMock,
  isSignInWithEmailLinkMock,
  signInWithEmailLinkMock,
  updatePasswordMock,
  signInWithEmailAndPasswordMock,
  signInWithPopupMock,
} = vi.hoisted(() => {
  const auth = { currentUser: null as unknown };
  return {
    authMock: auth,
    createUserWithEmailAndPasswordMock: vi.fn(),
    fetchSignInMethodsForEmailMock: vi.fn(),
    sendPasswordResetEmailMock: vi.fn(),
    sendSignInLinkToEmailMock: vi.fn(),
    isSignInWithEmailLinkMock: vi.fn(),
    signInWithEmailLinkMock: vi.fn(),
    updatePasswordMock: vi.fn(),
    signInWithEmailAndPasswordMock: vi.fn(),
    signInWithPopupMock: vi.fn(),
  };
});

const { apiFetchMock } = vi.hoisted(() => ({
  apiFetchMock: vi.fn(),
}));

const { syncDraftMock } = vi.hoisted(() => ({
  syncDraftMock: vi.fn(),
}));

vi.mock("../../src/routes/start/startSync", () => ({
  syncDraftToMe: syncDraftMock,
}));

vi.mock("firebase/auth", () => ({
  getAuth: () => authMock,
  setPersistence: () => Promise.resolve(),
  browserLocalPersistence: {},
  // A constructor mock: arrow functions cannot be called with `new`.
  GoogleAuthProvider: vi.fn(function GoogleAuthProvider() {
    return {};
  }),
  signInWithPopup: signInWithPopupMock,
  createUserWithEmailAndPassword: createUserWithEmailAndPasswordMock,
  signInWithEmailAndPassword: signInWithEmailAndPasswordMock,
  sendSignInLinkToEmail: sendSignInLinkToEmailMock,
  isSignInWithEmailLink: isSignInWithEmailLinkMock,
  signInWithEmailLink: signInWithEmailLinkMock,
  fetchSignInMethodsForEmail: fetchSignInMethodsForEmailMock,
  sendPasswordResetEmail: sendPasswordResetEmailMock,
  updatePassword: updatePasswordMock,
}));

vi.mock("../../src/lib/api", () => ({
  apiFetch: apiFetchMock,
}));

vi.mock("../../src/components/ui/select", () => ({
  Select: (props: {
    value?: { value: string; label: string } | null;
    onChange?: (value: { value: string; label: string } | null) => void;
    options?: { value: string; label: string }[];
    children?: unknown;
  }) => (
    <select
      value={props.value?.value ?? ""}
      onChange={(e) => {
        const next = (props.options || []).find(
          (option) => option.value === e.currentTarget.value,
        );
        props.onChange?.(next ?? null);
      }}
    >
      {(props.options || []).map((option) => (
        <option value={option.value}>{option.label}</option>
      ))}
      {props.children as never}
    </select>
  ),
  SelectContent: (props: { children?: unknown }) => <>{props.children}</>,
  SelectHiddenSelect: (props: { children?: unknown }) => <>{props.children}</>,
  SelectItem: (props: { children?: unknown }) => <>{props.children}</>,
  SelectLabel: (props: { children?: unknown }) => <>{props.children}</>,
  SelectTrigger: (props: { children?: unknown }) => <>{props.children}</>,
  SelectValue: (props: { children?: unknown }) => <>{props.children}</>,
}));

function mockApiUnauthorized() {
  apiFetchMock.mockResolvedValue({
    ok: false,
    status: 401,
    json: async () => ({}),
  });
}

describe("Login linking", () => {
  beforeEach(() => {
    authMock.currentUser = null;
    createUserWithEmailAndPasswordMock.mockReset();
    fetchSignInMethodsForEmailMock.mockReset();
    sendPasswordResetEmailMock.mockReset();
    sendSignInLinkToEmailMock.mockReset();
    isSignInWithEmailLinkMock.mockReset();
    signInWithEmailLinkMock.mockReset();
    updatePasswordMock.mockReset();
    signInWithEmailAndPasswordMock.mockReset();
    signInWithPopupMock.mockReset();
    apiFetchMock.mockReset();
    syncDraftMock.mockReset();
    syncDraftMock.mockResolvedValue("empty");
    localStorage.clear();
    mockApiUnauthorized();
  });

  it("sends email-link + stores pending password when email exists with emailLink method", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    createUserWithEmailAndPasswordMock.mockRejectedValue({
      code: "auth/email-already-in-use",
    });
    fetchSignInMethodsForEmailMock.mockResolvedValue(["emailLink"]);
    sendSignInLinkToEmailMock.mockResolvedValue(undefined);

    render(() => (
      <ThemeProvider>
        <I18nProvider>
          <Register />
        </I18nProvider>
      </ThemeProvider>
    ));

    fireEvent.input(screen.getByLabelText("Email"), {
      target: { value: "user@example.com" },
    });
    fireEvent.input(screen.getByLabelText("Password"), {
      target: { value: "secret123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));

    await waitFor(() => {
      expect(fetchSignInMethodsForEmailMock).toHaveBeenCalledWith(
        authMock,
        "user@example.com",
      );
      expect(sendSignInLinkToEmailMock).toHaveBeenCalled();
    });

    expect(localStorage.getItem("emailForSignIn")).toBe("user@example.com");
    expect(localStorage.getItem("pendingPasswordForSignIn")).toBe("secret123");

    expect(
      await screen.findByText(
        "This email already exists. We sent a sign-in link. Open it to sign in and enable password login.",
      ),
    ).toBeInTheDocument();
  });

  it("sets password after email-link sign-in when pending password exists", async () => {
    localStorage.setItem("emailForSignIn", "user@example.com");
    localStorage.setItem("pendingPasswordForSignIn", "secret123");

    isSignInWithEmailLinkMock.mockReturnValue(true);
    signInWithEmailLinkMock.mockImplementation(async () => {
      authMock.currentUser = { uid: "u1" };
    });
    updatePasswordMock.mockResolvedValue(undefined);

    render(() => (
      <ThemeProvider>

        <I18nProvider>
          <Login />
        </I18nProvider>

      </ThemeProvider>
    ));

    await waitFor(() => {
      expect(signInWithEmailLinkMock).toHaveBeenCalledWith(
        authMock,
        "user@example.com",
        expect.any(String),
      );
      expect(updatePasswordMock).toHaveBeenCalledWith(
        authMock.currentUser,
        "secret123",
      );
    });

    expect(localStorage.getItem("emailForSignIn")).toBeNull();
    expect(localStorage.getItem("pendingPasswordForSignIn")).toBeNull();
  });

  it("starts password recovery from login screen", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    sendPasswordResetEmailMock.mockResolvedValue(undefined);

    render(() => (
      <ThemeProvider>

        <I18nProvider>
          <Login />
        </I18nProvider>

      </ThemeProvider>
    ));

    fireEvent.input(screen.getByLabelText("Email"), {
      target: { value: "reset@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Forgot password?" }));

    await waitFor(() => {
      expect(sendPasswordResetEmailMock).toHaveBeenCalledWith(
        authMock,
        "reset@example.com",
      );
    });
    expect(
      await screen.findByText(
        "Password reset email sent. Check your inbox for next steps.",
      ),
    ).toBeInTheDocument();
  });

  describe("redirect of a signed-in student with a complete account", () => {
    const me = {
      role: "student",
      status: "disabled",
      selectedGoalId: "goal-1",
      selectedCourses: ["course-1"],
      profileForm: { submitted: true, telegram: "@alice" },
    };
    const originalLocation = window.location;
    let target = "";

    beforeEach(() => {
      target = "";
      Object.defineProperty(window, "location", {
        configurable: true,
        value: {
          origin: originalLocation.origin,
          get href() {
            return target || originalLocation.href;
          },
          set href(value: string) {
            target = value;
          },
        },
      });
      isSignInWithEmailLinkMock.mockReturnValue(false);
      apiFetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => me });
    });

    afterEach(() => {
      Object.defineProperty(window, "location", {
        configurable: true,
        value: originalLocation,
      });
    });

    const renderLogin = () =>
      render(() => (
        <ThemeProvider>
          <I18nProvider>
            <Login />
          </I18nProvider>
        </ThemeProvider>
      ));

    it("goes to payment right after the funnel", async () => {
      syncDraftMock.mockResolvedValue("synced");

      renderLogin();

      await waitFor(() => expect(target).toBe("/onboarding/checkout"));
    });

    it("goes home on a plain sign-in", async () => {
      renderLogin();

      await waitFor(() => expect(target).toBe("/student/home"));
    });
  });

  const renderScreen = (screenEl: () => JSX.Element) =>
    render(() => (
      <ThemeProvider>
        <I18nProvider>{screenEl()}</I18nProvider>
      </ThemeProvider>
    ));

  it("keeps the sign-in screen short and links to registration", () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    renderScreen(() => <Login />);

    expect(screen.getByRole("heading", { name: "Sign in to platform" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Email me a sign-in link instead" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Continue with Google/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Need an account? Register" })).toHaveAttribute(
      "href",
      "/register",
    );
  });

  it("hides the Telegram button unless it is enabled", () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    const { unmount } = renderScreen(() => <Login />);
    expect(screen.queryByRole("button", { name: "Telegram" })).not.toBeInTheDocument();
    unmount();

    vi.stubEnv("VITE_TELEGRAM_LOGIN", "true");
    renderScreen(() => <Login />);
    fireEvent.click(screen.getByRole("button", { name: "Telegram" }));
    expect(screen.getByRole("status")).toHaveTextContent("Sign in via Telegram: Coming soon");
    vi.unstubAllEnvs();
  });

  it("registers on its own screen, which links back to sign-in", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    createUserWithEmailAndPasswordMock.mockResolvedValue({});
    renderScreen(() => <Register />);

    expect(screen.getByRole("heading", { name: "Create account" })).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "new-password");
    expect(screen.queryByRole("button", { name: "Forgot password?" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Email me a sign-in link instead" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Telegram" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Already have an account? Sign in" })).toHaveAttribute(
      "href",
      "/login",
    );

    fireEvent.input(screen.getByLabelText("Email"), { target: { value: " new@example.com " } });
    fireEvent.input(screen.getByLabelText("Password"), { target: { value: "secret123" } });
    // Enter in a field submits the form.
    fireEvent.submit(screen.getByLabelText("Password").closest("form")!);

    await waitFor(() =>
      expect(createUserWithEmailAndPasswordMock).toHaveBeenCalledWith(
        authMock,
        "new@example.com",
        "secret123",
      ),
    );
    expect(signInWithEmailAndPasswordMock).not.toHaveBeenCalled();
  });

  it("signs in when the sign-in form is submitted", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    signInWithEmailAndPasswordMock.mockResolvedValue({});
    renderScreen(() => <Login />);

    fireEvent.input(screen.getByLabelText("Email"), { target: { value: "user@example.com" } });
    fireEvent.input(screen.getByLabelText("Password"), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() =>
      expect(signInWithEmailAndPasswordMock).toHaveBeenCalledWith(
        authMock,
        "user@example.com",
        "secret123",
      ),
    );
    expect(createUserWithEmailAndPasswordMock).not.toHaveBeenCalled();
  });
  it("puts a wrong-password error under the fields, marks them and clears it on typing", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    signInWithEmailAndPasswordMock.mockRejectedValue({ code: "auth/invalid-credential" });
    renderScreen(() => <Login />);

    const emailField = screen.getByLabelText("Email");
    const passwordField = screen.getByLabelText("Password");
    fireEvent.input(emailField, { target: { value: "user@example.com" } });
    fireEvent.input(passwordField, { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("id", "auth-error");
    expect(emailField).toHaveAttribute("aria-invalid", "true");
    expect(passwordField).toHaveAttribute("aria-invalid", "true");
    expect(passwordField).toHaveAttribute("aria-describedby", "auth-error");
    // The message follows the password field, not the top of the card.
    expect(passwordField.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(document.activeElement).toBe(emailField);

    fireEvent.input(passwordField, { target: { value: "right" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(passwordField).not.toHaveAttribute("aria-invalid");
  });

  it("keeps errors that are not about a field above the form", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    signInWithPopupMock.mockRejectedValue({ code: "auth/popup-closed-by-user" });
    renderScreen(() => <Login />);

    fireEvent.click(screen.getByRole("button", { name: /Continue with Google/ }));

    const alert = await screen.findByRole("alert");
    expect(alert.compareDocumentPosition(screen.getByLabelText("Email")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByLabelText("Email")).not.toHaveAttribute("aria-invalid");
  });

  it("shows that sign-in is in progress", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    signInWithEmailAndPasswordMock.mockReturnValue(new Promise(() => {}));
    renderScreen(() => <Login />);

    fireEvent.input(screen.getByLabelText("Email"), { target: { value: "user@example.com" } });
    fireEvent.input(screen.getByLabelText("Password"), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    const button = await screen.findByRole("button", { name: "Signing in…" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(screen.getByText("Signing in…", { selector: "p" })).toBeInTheDocument();
  });

  it("is usable from the keyboard: the eye toggle is focusable, reset link follows the password", () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    renderScreen(() => <Login />);

    const toggle = screen.getByRole("button", { name: "Show password" });
    expect(toggle).not.toHaveAttribute("tabindex");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "text");

    const reset = screen.getByRole("button", { name: "Forgot password?" });
    expect(
      screen.getByLabelText("Password").compareDocumentPosition(reset) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("gives each screen its own title and a still illustration", () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    document.title = "App";
    const { unmount, container } = renderScreen(() => <Login />);
    expect(document.title).toBe("Sign in to platform · StoryWalkers");
    expect(container.querySelector("img")).toHaveAttribute("src", "/start/anim/ill1-still.webp");
    unmount();
    expect(document.title).toBe("App");

    renderScreen(() => <Register />);
    expect(document.title).toBe("Create account · StoryWalkers");
  });
  it("reports empty fields next to them without calling Firebase", async () => {
    isSignInWithEmailLinkMock.mockReturnValue(false);
    renderScreen(() => <Register />);

    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Please enter your email first.");
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");

    fireEvent.input(screen.getByLabelText("Email"), { target: { value: "new@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Please enter your password first.");
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Email")).not.toHaveAttribute("aria-invalid");
    expect(createUserWithEmailAndPasswordMock).not.toHaveBeenCalled();
  });
});
