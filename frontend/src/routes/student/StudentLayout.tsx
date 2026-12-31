import { A, useLocation } from "@solidjs/router";
import { Show, createContext, createMemo, createSignal, type JSX, useContext } from "solid-js";
import { AppShell } from "../../components/AppShell";
import { Avatar, AvatarFallback } from "../../components/ui/avatar";
import { Icon } from "../../components/ui/icon";
import { useAuth } from "../../lib/auth";
import { useI18n } from "../../lib/i18n";
import { cn } from "../../lib/utils";
import { RequireAuth } from "../RequireAuth";
import { useStudentTheme } from "./useStudentTheme";

type StudentLayoutProps = {
  children?: JSX.Element;
  rightRail?: JSX.Element;
};

type StudentLayoutRailSetter = (content: JSX.Element | null) => void;

export const StudentLayoutRailContext = createContext<StudentLayoutRailSetter>();

export function useStudentLayoutRail() {
  return useContext(StudentLayoutRailContext);
}

export function StudentLayout(props: StudentLayoutProps) {
  useStudentTheme();
  const auth = useAuth();
  const { t } = useI18n();
  const location = useLocation();
  const studentNavItems = createMemo(() => [
    { href: "/student", label: t("student.layout.navDashboard"), icon: "dashboard" },
    { href: "/student/courses", label: t("student.layout.navCourses"), icon: "school" },
    { href: "/student/library", label: t("student.layout.navLibrary"), icon: "local_library" },
    { href: "/student/questions", label: t("student.layout.navCommunity"), icon: "group" },
  ]);

  const currentPath = () => location.pathname;
  const isActive = (href: string) =>
    href === "/student"
      ? currentPath() === href || currentPath() === "/student/home"
      : currentPath() === href || currentPath().startsWith(`${href}/`);
  const userInitials = () =>
    (auth.me()?.displayName || "Student")
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase() ?? "")
      .join("");
  const firstName = createMemo(
    () => auth.me()?.displayName?.trim().split(/\s+/)[0] || t("student.home.fallbackName"),
  );
  const studentLevel = createMemo(() => {
    const rawLevel = auth.me()?.level;
    return typeof rawLevel === "number" && rawLevel > 0 ? Math.floor(rawLevel) : 1;
  });
  const [leftRailContent, setLeftRailContent] = createSignal<JSX.Element | null>(null);

  const shell = (
    <div class="student-shell min-h-screen bg-background text-foreground">
      <StudentLayoutRailContext.Provider value={setLeftRailContent}>
        <AppShell
          title={t("student.layout.title")}
          roleLabel={t("student.layout.roleLabel")}
          userName={auth.me()?.displayName}
          showSettingsTrigger
          brandSlot={
            <div class="flex items-center gap-8">
              <A
                href="/student"
                class="st-display text-sm text-[var(--st-red)] sm:text-lg"
              >
                {t("student.layout.brand")}
              </A>
            </div>
          }
          hideLogout
          headerClass="border-[var(--st-ink)] bg-background/95"
          headerInnerClass="max-w-[1280px] px-4 py-3 sm:px-6 lg:px-8"
          mainClass={cn(
            "max-w-[1280px] px-4 py-6 sm:px-6 lg:px-8 lg:py-8",
            props.rightRail ? "pb-24 md:pb-8" : "pb-24 md:pb-8",
          )}
          userMenuSlot={
            <div class="flex items-center gap-3">
              <div class="flex items-center gap-3">
                <div class="hidden text-right sm:block">
                  <p class="text-xs font-bold leading-none text-foreground">
                    {auth.me()?.displayName || firstName()}
                  </p>
                  <p class="text-[10px] font-bold uppercase tracking-[0.14em] text-secondary">
                    {t("student.layout.levelLabel", { level: studentLevel() })}
                  </p>
                </div>
                <Avatar class="h-10 w-10 rounded-md border border-[var(--st-red-border)]">
                  <AvatarFallback class="bg-[var(--st-red-soft)] text-xs font-bold text-[var(--st-red-on-soft)]">
                    {userInitials()}
                  </AvatarFallback>
                </Avatar>
              </div>
            </div>
          }
          rightRail={props.rightRail}
          onLogout={() => {
            void auth.logout();
            window.location.href = "/";
          }}
        >
          <div class="grid gap-8 md:grid-cols-[220px_minmax(0,1fr)] lg:gap-10">
            <aside class="hidden md:block px-2 py-4">
              <div class="sticky top-24 space-y-7">
                <div class="px-2">
                  <div class="st-display text-sm">{t("student.layout.workspaceTitle")}</div>
                  <Show when={t("student.layout.workspaceSubtitle")}>
                    <div class="text-[10px] font-bold uppercase tracking-[0.14em] text-secondary">
                      {t("student.layout.workspaceSubtitle")}
                    </div>
                  </Show>
                </div>
                <nav class="grid gap-2">
                  {studentNavItems().map((item) => (
                    <A
                      href={item.href}
                      class="student-nav-link"
                      data-active={isActive(item.href) ? "true" : undefined}
                    >
                      <Icon name={item.icon} class="text-[18px]" />
                      <span>{item.label}</span>
                    </A>
                  ))}
                </nav>
                <Show when={leftRailContent()}>
                  <div class="px-2">{leftRailContent()}</div>
                </Show>
              </div>
            </aside>
            <div class="min-w-0">{props.children}</div>
          </div>
        </AppShell>
      </StudentLayoutRailContext.Provider>

      <nav
        class="fixed inset-x-0 bottom-0 z-40 flex h-20 items-center justify-around border-t border-[var(--st-ink)] bg-background px-2 md:hidden"
      >
        {studentNavItems().map((item) => (
          <A
            href={item.href}
            class={cn(
              "flex flex-col items-center gap-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-muted-foreground",
              isActive(item.href) ? "text-primary" : "",
            )}
          >
            <Icon name={item.icon} class="text-[20px]" />
            <span>{item.label}</span>
          </A>
        ))}
      </nav>
    </div>
  );

  return <RequireAuth role="student">{shell}</RequireAuth>;
}
