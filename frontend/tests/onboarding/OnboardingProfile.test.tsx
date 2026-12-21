import { fireEvent, render, screen, waitFor } from "@solidjs/testing-library";
import { createSignal } from "solid-js";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../src/lib/i18n";
import { OnboardingProfile } from "../../src/routes/onboarding/OnboardingProfile";

const TELEGRAM_LABEL = /^Telegram\b/;

const patchMeMock = vi.fn();
const navigateMock = vi.fn();
const [meState, setMeState] = createSignal<{
  uid: string;
  email: string;
  displayName: string;
  role: string;
  status: string;
  selectedGoalId: string | null;
  profileForm: {
    firstName: string | null;
    lastName: string | null;
    aboutMe: string | null;
    submitted?: boolean | null;
    telegram: string | null;
    socialLinks: string[];
    socialUrl: string | null;
    notes: string | null;
  };
  selectedCourses: string[];
  subscriptionSelected: boolean | null;
} | null>(null);

function makeMe(overrides: Record<string, unknown> = {}) {
  return {
    uid: "u1",
    email: "u1@example.com",
    displayName: "User One",
    role: "student",
    status: "active",
    selectedGoalId: "goal-1",
    profileForm: {
      firstName: null,
      lastName: null,
      aboutMe: null,
      submitted: null,
      telegram: null,
      socialLinks: [],
      socialUrl: null,
      notes: null,
    },
    selectedCourses: [],
    subscriptionSelected: null,
    ...overrides,
  };
}

vi.mock("@solidjs/router", () => ({
  A: (props: { href: string; children: unknown; class?: string }) => (
    <a href={props.href} class={props.class}>
      {props.children}
    </a>
  ),
  useNavigate: () => navigateMock,
}));

vi.mock("../../src/lib/auth", () => ({
  useAuth: () => ({
    me: meState,
    patchMe: patchMeMock,
  }),
}));

vi.mock("../../src/routes/onboarding/OnboardingLayout", () => ({
  OnboardingLayout: (props: { children?: unknown }) => <>{props.children}</>,
}));

describe("OnboardingProfile", () => {
  beforeEach(() => {
    patchMeMock.mockReset();
    navigateMock.mockReset();
    setMeState(makeMe());
  });

  it("submits profile form via PATCH /me", async () => {
    patchMeMock.mockResolvedValue({});
    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    fireEvent.input(screen.getByLabelText("First name"), {
      target: { value: "Alice" },
    });
    fireEvent.input(screen.getByLabelText("Last name"), {
      target: { value: "Rivera" },
    });
    fireEvent.input(screen.getByLabelText("About me"), {
      target: { value: "I want to become a better storyteller." },
    });
    fireEvent.input(screen.getByLabelText(TELEGRAM_LABEL), {
      target: { value: "@alice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add link" }));
    fireEvent.input(screen.getByPlaceholderText("https://instagram.com/yourname"), {
      target: { value: "https://example.com/alice" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Save profile" }));

    await waitFor(() => {
      expect(patchMeMock).toHaveBeenCalledWith({
        profileForm: {
          firstName: "Alice",
          lastName: "Rivera",
          aboutMe: "I want to become a better storyteller.",
          submitted: true,
          telegram: "@alice",
          socialLinks: ["https://example.com/alice"],
          socialUrl: "https://example.com/alice",
        },
      });
    });
  });

  it("returns to the funnel on Next when no path is picked", async () => {
    patchMeMock.mockResolvedValue({});
    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    expect(screen.getByLabelText("Email")).toHaveValue("u1@example.com");

    fireEvent.input(screen.getByLabelText("About me"), {
      target: { value: "I want to become a better storyteller." },
    });
    fireEvent.input(screen.getByLabelText(TELEGRAM_LABEL), {
      target: { value: "@alice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() => {
      expect(patchMeMock).toHaveBeenCalled();
      expect(navigateMock).toHaveBeenCalledWith("/start");
    });
  });

  it("continues to checkout on Next when a path is picked", async () => {
    patchMeMock.mockResolvedValue({});
    setMeState(makeMe({ selectedCourses: ["course-1"] }));
    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    fireEvent.input(screen.getByLabelText(TELEGRAM_LABEL), {
      target: { value: "@alice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() => {
      expect(navigateMock).toHaveBeenCalledWith("/onboarding/checkout");
    });
  });

  it("requires telegram on the expert track, where the consultation happens", async () => {
    setMeState(makeMe({ youtubeOnboarding: { hasChannel: true, track: "expert" } }));
    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    expect(
      screen.getByText(
        "Your consultation with an expert happens in Telegram. Without your handle we can't get in touch with you.",
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save profile" }));

    expect(patchMeMock).not.toHaveBeenCalled();
    expect(screen.getByText("Telegram is required.")).toBeInTheDocument();
  });

  it("saves without telegram on the self-serve track", async () => {
    patchMeMock.mockResolvedValue({});
    setMeState(makeMe({ youtubeOnboarding: { hasChannel: false, track: "self_serve" } }));
    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    expect(screen.getByLabelText(TELEGRAM_LABEL)).not.toBeRequired();
    expect(screen.queryByText("*")).not.toBeInTheDocument();
    expect(screen.queryByText(/consultation with an expert/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save profile" }));

    await waitFor(() => {
      expect(patchMeMock).toHaveBeenCalledWith(
        expect.objectContaining({
          profileForm: expect.objectContaining({ submitted: true, telegram: null }),
        }),
      );
    });
    expect(screen.queryByText("Telegram is required.")).not.toBeInTheDocument();
  });

  it("hydrates profile fields when auth data arrives after initial render", async () => {
    setMeState(null);

    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    expect(screen.getByLabelText("First name")).toHaveValue("");
    expect(screen.getByLabelText("Email")).toHaveValue("");

    setMeState(
      makeMe({
        displayName: "Alice Rivera",
        profileForm: {
          firstName: null,
          lastName: null,
          aboutMe: "Existing bio",
          submitted: true,
          telegram: "@alice",
          socialLinks: ["https://example.com/alice"],
          socialUrl: "https://example.com/alice",
          notes: "Existing bio",
        },
      }),
    );

    await waitFor(() => {
      expect(screen.getByLabelText("First name")).toHaveValue("Alice");
      expect(screen.getByLabelText("Last name")).toHaveValue("Rivera");
      expect(screen.getByLabelText("About me")).toHaveValue("Existing bio");
      expect(screen.getByLabelText(TELEGRAM_LABEL)).toHaveValue("@alice");
      expect(screen.getByLabelText("Email")).toHaveValue("u1@example.com");
      expect(screen.getByDisplayValue("https://example.com/alice")).toBeInTheDocument();
    });
  });

  it("falls back to displayName when backend profileForm does not expose name fields", async () => {
    patchMeMock.mockResolvedValue({});
    setMeState({
      ...makeMe(),
      profileForm: {
        aboutMe: null,
        telegram: null,
        socialLinks: [],
        socialUrl: null,
        notes: null,
      } as never,
    });

    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    fireEvent.input(screen.getByLabelText("First name"), {
      target: { value: "Alice" },
    });
    fireEvent.input(screen.getByLabelText("Last name"), {
      target: { value: "Rivera" },
    });
    fireEvent.input(screen.getByLabelText("About me"), {
      target: { value: "I want to become a better storyteller." },
    });
    fireEvent.input(screen.getByLabelText(TELEGRAM_LABEL), {
      target: { value: "@alice" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Save profile" }));

    await waitFor(() => {
      expect(patchMeMock).toHaveBeenCalledWith({
        displayName: "Alice Rivera",
        profileForm: {
          aboutMe: "I want to become a better storyteller.",
          submitted: true,
          telegram: "@alice",
          socialLinks: [],
          socialUrl: null,
        },
      });
    });
  });

  it("renders the personal info text before the fields", () => {
    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    expect(
      screen.getByText(
        "This step is about your personal information. You can stay anonymous and share as much or as little as you want. At the same time, the better our team knows you, the easier it is for us to support your learning. We review the social links you share and use that context to optimize the learning process.",
      ),
    ).toBeInTheDocument();
  });

  it("marks telegram as a required field on the expert track", () => {
    setMeState(makeMe({ youtubeOnboarding: { hasChannel: true, track: "expert" } }));
    render(() => (
      <I18nProvider>
        <OnboardingProfile />
      </I18nProvider>
    ));

    const telegramInput = screen.getByLabelText(TELEGRAM_LABEL);
    expect(telegramInput).toBeRequired();
    expect(screen.getByText("*")).toHaveClass("text-red-600");
  });
});
