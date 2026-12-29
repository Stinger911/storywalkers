import { cleanup, fireEvent, render, screen, waitFor } from "@solidjs/testing-library";
import { afterEach, vi } from "vitest";

import { StudentHome } from "../../src/routes/student/StudentHome";
import { I18nProvider } from "../../src/lib/i18n";
import { useMe } from "../../src/lib/useMe";
import { useMyPlan } from "../../src/routes/student/studentPlanContext";
import { showToast } from "../../src/components/ui/toast";

vi.mock("../../src/components/ui/editable-display-name", () => ({
  EditableDisplayName: (props: { displayName?: string; email?: string }) => (
    <span>{props.displayName || props.email}</span>
  ),
}));

vi.mock("../../src/lib/useMe", () => ({
  useMe: vi.fn(),
}));

vi.mock("../../src/routes/student/studentPlanContext", () => ({
  useMyPlan: vi.fn(),
}));

vi.mock("../../src/components/ui/toast", () => ({
  showToast: vi.fn(),
}));

vi.mock("../../src/components/ui/dialog", () => ({
  Dialog: (props: {
    open?: boolean;
    children: unknown;
    onOpenChange?: (open: boolean) => void;
  }) => <>{props.open ? props.children : null}</>,
  DialogContent: (props: { children: unknown; class?: string }) => (
    <div role="dialog" class={props.class}>
      {props.children}
    </div>
  ),
  DialogHeader: (props: { children: unknown; class?: string }) => (
    <div class={props.class}>{props.children}</div>
  ),
  DialogFooter: (props: { children: unknown; class?: string }) => (
    <div class={props.class}>{props.children}</div>
  ),
  DialogTitle: (props: { children: unknown; class?: string }) => (
    <h2 class={props.class}>{props.children}</h2>
  ),
  DialogDescription: (props: { children: unknown; class?: string }) => (
    <p class={props.class}>{props.children}</p>
  ),
}));

const useMeMock = vi.mocked(useMe);
const useMyPlanMock = vi.mocked(useMyPlan);
const showToastMock = vi.mocked(showToast);

type PlanValue = ReturnType<typeof useMyPlan>;

// Fills the context fields most tests don't care about (courses, stepsByCourseId).
const mockPlanValue = (value: Partial<PlanValue>) => {
  const steps = value.steps ?? (() => []);
  useMyPlanMock.mockReturnValue({
    courses: () => [],
    stepsByCourseId: () => {
      const grouped = new Map<string, ReturnType<typeof steps>>();
      for (const step of steps()) {
        const courseId =
          (step as { courseId?: string }).courseId?.trim() || "__legacy__";
        const current = grouped.get(courseId) ?? [];
        current.push(step);
        grouped.set(courseId, current);
      }
      return grouped;
    },
    ...value,
  } as PlanValue);
};

afterEach(async () => {
  await new Promise((resolve) => setTimeout(resolve, 0));
  cleanup();
});

describe("StudentHome", () => {
  let markStepDoneMock: ReturnType<typeof vi.fn>;
  let completeStepMock: ReturnType<typeof vi.fn>;
  let openMaterialMock: ReturnType<typeof vi.fn>;

  const makeStep = (overrides: Record<string, unknown> = {}) => ({
    id: "s1",
    title: "Import footage",
    description: "Bring clips into the editor",
    materialUrl: "",
    order: 0,
    isDone: false,
    isLocked: false,
    doneComment: null,
    doneLink: null,
    ...overrides,
  });

  beforeEach(() => {
    markStepDoneMock = vi.fn();
    completeStepMock = vi.fn();
    openMaterialMock = vi.fn();
    useMeMock.mockReturnValue({
      me: () => ({
        displayName: "Alex Rivera",
        email: "alex@example.com",
        roleRaw: "student",
      }),
    });
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [makeStep()],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 1, done: 0, percent: 0 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });
    showToastMock.mockReset();
  });

  it("renders greeting and steps", () => {
    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));
    expect(screen.getByText("Welcome back, Alex")).toBeInTheDocument();
    expect(screen.getByText("Your learning space")).toBeInTheDocument();
    expect(screen.getByText("Path steps")).toBeInTheDocument();
    expect(
      screen.getByText("Your learning path is waiting. You’ve completed 0% of your goal."),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Import footage").length).toBeGreaterThan(0);
    expect(screen.getByText("Current step")).toBeInTheDocument();
    expect(screen.getByLabelText("Learning path map")).toBeInTheDocument();
  });

  it("embeds official youtube lesson links in the lesson popup", () => {
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [makeStep({ materialUrl: "https://youtu.be/dQw4w9WgXcQ" })],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 1, done: 0, percent: 0 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });

    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /import footage/i }));

    const frame = screen.getByTitle("Import footage");
    expect(frame.tagName).toBe("IFRAME");
    expect(frame).toHaveAttribute(
      "src",
      "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?rel=0",
    );
  });

  it("renders lesson descriptions as markdown", async () => {
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [makeStep({ description: "**Bold** with [link](https://example.com)" })],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 1, done: 0, percent: 0 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });

    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /import footage/i }));

    await waitFor(() => {
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });
    expect(screen.getAllByText("Bold")[0].tagName).toBe("STRONG");
    expect(
      screen.getAllByRole("link", { name: "link" }).every((link) =>
        link.getAttribute("href") === "https://example.com",
      ),
    ).toBe(true);
  });

  it("opens the selected lesson in a full-page popup and updates it on click", async () => {
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [
        makeStep({
          id: "s1",
          title: "Import footage",
          description: "Bring clips into the editor",
          order: 0,
        }),
        makeStep({
          id: "s2",
          title: "Trim rough cut",
          description: "Shape the first clean sequence",
          order: 1,
        }),
      ],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 2, done: 0, percent: 0 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });

    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /trim rough cut/i }));

    await waitFor(() => {
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });
    expect(screen.getAllByRole("heading", { name: "Trim rough cut" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /trim rough cut/i, hidden: true })).toHaveAttribute(
      "aria-current",
      "true",
    );
  });

  it("does not embed non-youtube lesson links", async () => {
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [makeStep({ materialUrl: "https://example.com/lesson" })],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 1, done: 0, percent: 0 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });

    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /import footage/i }));

    await waitFor(() => {
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });
    expect(screen.queryByTitle("Import footage")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Open" }).length).toBeGreaterThan(0);
  });

  it("shows empty goal state when no plan", () => {
    mockPlanValue({
      plan: () => null,
      goal: () => null,
      steps: () => [],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 0, done: 0, percent: 0 }),
      markStepDone: vi.fn(),
      completeStep: vi.fn(),
      openMaterial: openMaterialMock,
    });
    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));
    expect(screen.getByText("No goal assigned")).toBeInTheDocument();
  });

  it("falls back to email when display name missing", () => {
    useMeMock.mockReturnValue({
      me: () => ({ displayName: "", email: "fallback@example.com", roleRaw: "student" }),
    });
    mockPlanValue({
      plan: () => null,
      goal: () => null,
      steps: () => [],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 0, done: 0, percent: 0 }),
      markStepDone: vi.fn(),
      completeStep: vi.fn(),
      openMaterial: openMaterialMock,
    });
    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));
    expect(screen.getByText("Welcome back, there")).toBeInTheDocument();
  });

  it("opens complete modal and cancels without changing state", async () => {
    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /import footage/i }));
    fireEvent.click(screen.getByRole("button", { name: "Mark as complete" }));
    expect(screen.getByText("Comment (optional)")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Cancel"));

    expect(completeStepMock).not.toHaveBeenCalled();
    expect(markStepDoneMock).not.toHaveBeenCalled();
  });

  it("submits completion payload and shows loading state", async () => {
    let resolveComplete: () => void = () => {};
    completeStepMock.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          resolveComplete = resolve;
        }),
    );
    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /import footage/i }));
    fireEvent.click(screen.getByRole("button", { name: "Mark as complete" }));
    fireEvent.input(screen.getByLabelText("Comment (optional)"), {
      target: { value: "comment" },
    });
    fireEvent.input(screen.getByLabelText("Link (optional)"), {
      target: { value: "https://example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Complete step" }));

    expect(completeStepMock).toHaveBeenCalledWith("s1", {
      comment: "comment",
      link: "https://example.com",
    });
    expect(screen.getByText("Cancel")).toBeDisabled();

    resolveComplete();
  });

  it("shows toast when completion request fails", async () => {
    completeStepMock.mockRejectedValue(new Error("Backend failed"));
    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /import footage/i }));
    fireEvent.click(screen.getByRole("button", { name: "Mark as complete" }));
    fireEvent.click(screen.getByRole("button", { name: "Complete step" }));

    await waitFor(() => {
      expect(showToastMock).toHaveBeenCalledWith(
        expect.objectContaining({
          variant: "error",
          description: "Backend failed",
        }),
      );
    });
  });

  it("renders locked lesson state and disables lesson actions in the popup", () => {
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [
        makeStep({
          title: "Locked lesson",
          description: "Finish previous work first",
          isLocked: true,
          materialUrl: "https://example.com/lesson",
        }),
      ],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 1, done: 0, percent: 0 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });

    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /locked lesson/i }));

    expect(screen.getAllByText("Complete the previous steps first").length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Open" }).every((button) => button.hasAttribute("disabled"))).toBe(true);
    expect(screen.getAllByRole("button", { name: "Mark as complete" }).every((button) => button.hasAttribute("disabled"))).toBe(true);
  });

  it("renders done comment and link only when values exist", () => {
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [
        makeStep({
          doneComment: "Готово",
          doneLink: "https://example.com/work",
          isDone: true,
        }),
        makeStep({
          id: "s2",
          title: "Export",
          description: "Export final video",
          doneComment: null,
          doneLink: null,
          isDone: true,
          order: 1,
        }),
      ],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 2, done: 2, percent: 100 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });
    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /#01 Import footage/i }));

    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("Comment:")).toBeInTheDocument();
    expect(screen.getAllByText("Готово").length).toBeGreaterThan(0);
    const link = screen.getByRole("link", { name: "https://example.com/work" });
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");

    const commentLabels = screen.getAllByText("Comment:");
    const linkLabels = screen.getAllByText("Link:");
    expect(commentLabels).toHaveLength(1);
    expect(linkLabels).toHaveLength(1);
  });

  it("selects a step from the path map and toggles a completed step back to incomplete", async () => {
    mockPlanValue({
      plan: () => ({ studentUid: "u1", goalId: "g1" }),
      goal: () => ({ title: "Video Editing Basics", description: "Learn the workflow." }),
      steps: () => [
        makeStep({ id: "s1", title: "Import footage", isDone: true }),
        makeStep({ id: "s2", title: "Cut selects", order: 1 }),
      ],
      loading: () => false,
      error: () => null,
      progress: () => ({ total: 2, done: 1, percent: 50 }),
      markStepDone: markStepDoneMock,
      completeStep: completeStepMock,
      openMaterial: openMaterialMock,
    });

    render(() => (
      <I18nProvider>
        <StudentHome />
      </I18nProvider>
    ));

    fireEvent.click(screen.getByRole("button", { name: /cut selects/i }));
    expect(screen.getByRole("heading", { name: "Cut selects" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /#01 Import footage/i, hidden: true }));
    expect(screen.getByRole("heading", { name: "Import footage" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Mark as incomplete" }));

    await waitFor(() => {
      expect(markStepDoneMock).toHaveBeenCalledWith("s1", false);
    });
  });
});
