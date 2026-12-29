import { createEffect, createMemo, createSignal, type JSX } from "solid-js";

import { listGoals, getStudentPlan, getStudentPlanSteps, type Goal } from "../../lib/adminApi";
import { safeExternalUrl } from "../../lib/safeUrl";
import type { PlanStep as ApiPlanStep } from "../../lib/studentApi";
import { StudentPlanContext, type StudentPlan, type StudentPlanState } from "../student/studentPlanContext";
import type { StudentPathStep } from "../student/studentPathTypes";

export function AdminStudentPreviewPlanProvider(props: {
  uid: string;
  children: JSX.Element;
}) {
  const [plan, setPlan] = createSignal<StudentPlan | null>(null);
  const [goal, setGoal] = createSignal<Goal | null>(null);
  const [steps, setSteps] = createSignal<StudentPathStep[]>([]);
  const [loading, setLoading] = createSignal(true);
  const [error, setError] = createSignal<string | null>(null);

  const reload = async () => {
    setLoading(true);
    setError(null);
    try {
      const [planData, goalsData] = await Promise.all([
        getStudentPlan(props.uid).catch(() => null),
        listGoals(),
      ]);
      const stepsData = planData
        ? await getStudentPlanSteps(props.uid).catch(() => ({ items: [] }))
        : { items: [] };

      if (!planData) {
        setPlan(null);
        setGoal(null);
        setSteps([]);
        return;
      }

      setPlan({
        studentUid: planData.studentUid,
        goalId: planData.goalId,
      });
      setGoal(goalsData.items.find((item) => item.id === planData.goalId) || null);
      setSteps(
        stepsData.items
          .slice()
          .sort((a, b) => a.order - b.order)
          .map((step: ApiPlanStep) => ({
            id: step.stepId,
            courseId: step.courseId ?? null,
            title: step.title,
            description: step.description,
            materialUrl: step.materialUrl,
            order: step.order,
            isDone: step.isDone,
            isLocked: false,
            doneAt: step.doneAt as { toDate?: () => Date } | null,
            doneComment: step.doneComment ?? null,
            doneLink: step.doneLink ?? null,
          })),
      );
    } catch (err) {
      setError((err as Error).message);
      setPlan(null);
      setGoal(null);
      setSteps([]);
    } finally {
      setLoading(false);
    }
  };

  createEffect(() => {
    void reload();
  });

  const progress = createMemo(() => {
    const total = steps().length;
    const done = steps().filter((step) => step.isDone).length;
    const percent = total ? Math.round((done / total) * 100) : 0;
    return { total, done, percent };
  });

  const courses = () => [];

  const stepsByCourseId = createMemo(() => {
    const grouped = new Map<string, StudentPathStep[]>();
    for (const step of steps()) {
      const courseId = step.courseId?.trim() || "__legacy__";
      const current = grouped.get(courseId) ?? [];
      current.push(step);
      grouped.set(courseId, current);
    }
    return grouped;
  });

  const openMaterial = (url?: string | null) => {
    const safeUrl = safeExternalUrl(url);
    if (!safeUrl) return;
    window.open(safeUrl, "_blank", "noopener,noreferrer");
  };

  const value: StudentPlanState = {
    plan,
    goal,
    courses,
    steps,
    stepsByCourseId,
    loading,
    error,
    progress,
    reload,
    markStepDone: async () => {
      throw new Error("Preview mode is read-only");
    },
    completeStep: async () => {
      throw new Error("Preview mode is read-only");
    },
    openMaterial,
  };

  return (
    <StudentPlanContext.Provider value={value}>
      {props.children}
    </StudentPlanContext.Provider>
  );
}
