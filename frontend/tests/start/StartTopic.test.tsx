import { render, screen } from "@solidjs/testing-library";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../src/lib/i18n";
import { StartTopic } from "../../src/routes/start/StartTopic";
import { clearDraft, writeDraft } from "../../src/routes/start/startDraft";

const navigateMock = vi.fn();

vi.mock("@solidjs/router", () => ({
  useNavigate: () => navigateMock,
}));

const CHANNEL_SUBTITLE =
  "Unfortunately, we can't tell your channel's topic from the link yet, so please pick it yourself.";
const NEW_CHANNEL_QUESTION =
  "Which topic would you like to work in? Nothing is locked in - you can change it later.";

function renderPage() {
  return render(() => (
    <I18nProvider>
      <StartTopic />
    </I18nProvider>
  ));
}

describe("StartTopic", () => {
  beforeEach(() => {
    clearDraft();
    navigateMock.mockReset();
  });

  it("asks channel owners to pick their channel's topic themselves", () => {
    writeDraft({
      hasChannel: true,
      channel: {
        channelId: "UC123",
        title: "StoryWalkers",
        url: "https://youtube.com/@storywalkers",
        subscriberCount: 1500,
        hiddenSubscriberCount: false,
        videoCount: 42,
        viewCount: 120000,
      },
    });
    renderPage();

    expect(screen.getByText(CHANNEL_SUBTITLE)).toBeInTheDocument();
    expect(screen.queryByText(NEW_CHANNEL_QUESTION)).not.toBeInTheDocument();
  });

  it("asks people starting a channel which topic they would like", () => {
    writeDraft({ hasChannel: false, channel: null });
    renderPage();

    expect(screen.getByText(NEW_CHANNEL_QUESTION)).toBeInTheDocument();
    expect(screen.queryByText(CHANNEL_SUBTITLE)).not.toBeInTheDocument();
  });
});
