import { For, Show, createEffect, createSignal, onCleanup, onMount, type JSX } from "solid-js";
import {
  GoogleAuthProvider,
  signInWithPopup,
  createUserWithEmailAndPassword,
  signInWithEmailAndPassword,
  sendPasswordResetEmail,
  sendSignInLinkToEmail,
  isSignInWithEmailLink,
  signInWithEmailLink,
  fetchSignInMethodsForEmail,
  updatePassword,
} from "firebase/auth";
import type { FirebaseError } from "firebase/app";
import { auth } from "../lib/firebase";

import { Icon } from "../components/ui/icon";
import { type MeProfile } from "../lib/auth";
import { apiFetch } from "../lib/api";
import { useI18n } from "../lib/i18n";
import {
  getNextOnboardingStep,
  isOnboardingIncomplete,
  onboardingPath,
} from "./onboarding/onboardingState";
import { Illustration } from "./start/StartLayout";
import { syncDraftToMe } from "./start/startSync";
import { StartButton, StartError, StartInput, StartPage } from "./start/StartUi";

function friendlyAuthError(
  err: unknown,
  t: (key: string, params?: Record<string, string | number>) => string,
): string {
  const e = err as Partial<FirebaseError> & { code?: string; message?: string };

  switch (e.code) {
    case "auth/unauthorized-domain":
      return t("login.errors.unauthorizedDomain");
    case "auth/account-exists-with-different-credential":
      return t("login.errors.accountExists");
    case "auth/popup-closed-by-user":
      return t("login.errors.popupClosed");
    case "auth/invalid-email":
      return t("login.errors.invalidEmail");
    case "auth/invalid-credential":
    case "auth/invalid-login-credentials":
    case "auth/user-not-found":
    case "auth/wrong-password":
      return t("login.errors.wrongPassword");
    case "auth/too-many-requests":
      return t("login.errors.tooManyRequests");
    case "auth/missing-email":
      return t("login.errors.missingEmail");
    case "auth/missing-password":
      return t("login.errors.missingPassword");
    case "auth/email-already-in-use":
      return t("login.errors.emailAlreadyInUse");
    case "auth/weak-password":
      return t("login.errors.weakPassword");
    default:
      return t("login.errors.generic");
  }
}

/** Which field an auth error is about, so the message sits under it and the field is marked invalid. */
type ErrorField = "email" | "password" | "both" | null;

export function errorFieldFor(err: unknown): ErrorField {
  switch ((err as { code?: string })?.code) {
    case "auth/invalid-email":
    case "auth/missing-email":
    case "auth/email-already-in-use":
      return "email";
    case "auth/missing-password":
    case "auth/weak-password":
      return "password";
    case "auth/invalid-credential":
    case "auth/invalid-login-credentials":
    case "auth/user-not-found":
    case "auth/wrong-password":
      return "both";
    default:
      return null;
  }
}

type AuthMode = "sign-in" | "register";
type AuthAction = "submit" | "link" | "google" | "reset";

/** The Telegram button stays hidden until VITE_TELEGRAM_LOGIN=true (Telegram sign-in is not built yet). */
const telegramLoginEnabled = () => import.meta.env.VITE_TELEGRAM_LOGIN === "true";

/** /login: email + password, with an email link and Google as alternatives. */
export function Login() {
  return <AuthScreen mode="sign-in" />;
}

/** /register: a separate screen so it can be linked to directly (ads, referral links, the /start funnel). */
export function Register() {
  return <AuthScreen mode="register" />;
}

function AuthScreen(props: { mode: AuthMode }) {
  const { t, locale, setLocale } = useI18n();
  const isRegister = () => props.mode === "register";
  const telegram = telegramLoginEnabled();
  const [showPassword, setShowPassword] = createSignal(false);
  const [email, setEmail] = createSignal("");
  const [password, setPassword] = createSignal("");
  // The action in flight (null = idle): drives the disabled state and the busy label of its button.
  const [action, setAction] = createSignal<AuthAction | null>(null);
  const busy = () => action() !== null;
  const [info, setInfo] = createSignal<string | null>(null);
  const [error, setError] = createSignal<string | null>(null);
  const [errorField, setErrorField] = createSignal<ErrorField>(null);
  let emailInput: HTMLInputElement | undefined;
  let passwordInput: HTMLInputElement | undefined;

  const clearMessages = () => {
    setError(null);
    setErrorField(null);
    setInfo(null);
  };

  /** Show an auth error next to the field it is about (or above the form) and move focus there. */
  const fail = (err: unknown) => {
    const field = errorFieldFor(err);
    setError(friendlyAuthError(err, t));
    setErrorField(field);
    if (field === "email" || field === "both") emailInput?.focus();
    else if (field === "password") passwordInput?.focus();
  };
  const fieldInvalid = (field: "email" | "password") =>
    errorField() === field || errorField() === "both";

  // Each screen gets its own tab title; restore the app's title when leaving.
  const appTitle = document.title;
  createEffect(() => {
    document.title = `${isRegister() ? t("login.platformTitleRegister") : t("login.platformTitle")} · StoryWalkers`;
  });
  onCleanup(() => {
    document.title = appTitle;
  });
  const pendingPasswordStorageKey = "pendingPasswordForSignIn";

  const googleProvider = new GoogleAuthProvider();

  const actionCodeSettings = () => ({
    url: `${window.location.origin}/login`,
    handleCodeInApp: true,
  });

  async function onEmailPasswordLogin() {
    clearMessages();
    setAction("submit");
    try {
      await signInWithEmailAndPassword(auth, email().trim(), password());
      setInfo(t("login.messages.signedIn"));
      await redirectIfLoggedIn();
    } catch (e) {
      fail(e);
    } finally {
      setAction(null);
    }
  }

  async function onPasswordReset() {
    clearMessages();
    setAction("reset");
    try {
      const userEmail = email().trim();
      if (!userEmail) {
        throw Object.assign(new Error("missing email"), {
          code: "auth/missing-email",
        });
      }
      await sendPasswordResetEmail(auth, userEmail);
      setInfo(t("login.messages.passwordResetSent"));
    } catch (e) {
      fail(e);
    } finally {
      setAction(null);
    }
  }

  async function onEmailPasswordRegister() {
    clearMessages();
    setAction("submit");
    try {
      const userEmail = email().trim();
      const userPassword = password();
      await createUserWithEmailAndPassword(auth, userEmail, userPassword);
      setInfo(t("login.messages.accountCreated"));
      await redirectIfLoggedIn();
    } catch (e) {
      const authError = e as Partial<FirebaseError> & { code?: string };
      const userEmail = email().trim();
      const userPassword = password();
      if (authError.code === "auth/email-already-in-use" && userEmail) {
        try {
          const methods = await fetchSignInMethodsForEmail(auth, userEmail);
          if (methods.includes("password")) {
            await signInWithEmailAndPassword(auth, userEmail, userPassword);
            setInfo(t("login.messages.signedIn"));
            await redirectIfLoggedIn();
            return;
          }
          if (methods.includes("emailLink")) {
            window.localStorage.setItem("emailForSignIn", userEmail);
            window.localStorage.setItem(pendingPasswordStorageKey, userPassword);
            await sendSignInLinkToEmail(auth, userEmail, actionCodeSettings());
            setInfo(t("login.messages.emailLinkSentSetPassword"));
            return;
          }
        } catch {
          // fall through
        }
      }
      fail(e);
    } finally {
      setAction(null);
    }
  }

  async function onGoogleLogin() {
    clearMessages();
    setAction("google");
    try {
      await signInWithPopup(auth, googleProvider);
      setInfo(t("login.messages.googleSuccess"));
      await redirectIfLoggedIn();
    } catch (e) {
      fail(e);
    } finally {
      setAction(null);
    }
  }

  async function onSendEmailLink() {
    clearMessages();
    setAction("link");
    try {
      const e = email().trim();
      if (!e)
        throw Object.assign(new Error("missing email"), {
          code: "auth/missing-email",
        });
      const methods = await fetchSignInMethodsForEmail(auth, e);
      if (methods.length > 0 && !methods.includes("emailLink")) {
        setInfo(t("login.messages.emailLinkHint"));
      }
      await sendSignInLinkToEmail(auth, e, actionCodeSettings());
      window.localStorage.setItem("emailForSignIn", e);
      window.localStorage.removeItem(pendingPasswordStorageKey);
      setInfo(t("login.messages.emailLinkSent"));
    } catch (e) {
      fail(e);
    } finally {
      setAction(null);
    }
  }

  async function redirectIfLoggedIn(silent = false) {
    // Answers collected before registration are saved first, so /api/me below
    // already reflects the goal and the path chosen in the funnel.
    const synced = await syncDraftToMe();
    const response = await apiFetch("/api/me");
    if (response.ok) {
      const data = (await response.json()) as MeProfile;
      if (!data) {
        if (!silent) setError(t("login.errors.profileMissing"));
        return;
      }
      if (!data.role) {
        if (!silent) setError(t("login.errors.roleMissing"));
        return;
      }
      if (data.role === "staff") {
        window.location.href = "/admin/home";
      } else {
        // A student who has just finished the funnel continues to payment (or to
        // the expert) even with a complete account: sending them home would show
        // an unpaid account the blocked page.
        if (!isOnboardingIncomplete(data) && synced !== "synced") {
          window.location.href = "/student/home";
          return;
        }
        const step = getNextOnboardingStep(data);
        // Answers were saved but the path could not be resolved: show the plan
        // step, which reports the problem, rather than the first question.
        window.location.href =
          step === "start" && synced === "synced"
            ? "/start/plan"
            : onboardingPath(step);
      }
    } else if (!silent) {
      setError(t("login.errors.profileMissing"));
    }
  }

  async function tryCompleteEmailLinkSignIn() {
    clearMessages();
    if (!isSignInWithEmailLink(auth, window.location.href)) return;
    setAction("link");
    try {
      const storedEmail = window.localStorage.getItem("emailForSignIn");
      const e = storedEmail || email().trim();
      if (!e) {
        setError(t("login.errors.missingEmailForLink"));
        return;
      }
      await signInWithEmailLink(auth, e, window.location.href);
      window.localStorage.removeItem("emailForSignIn");
      const pendingPassword = window.localStorage.getItem(pendingPasswordStorageKey);
      if (pendingPassword && auth.currentUser) {
        await updatePassword(auth.currentUser, pendingPassword);
        window.localStorage.removeItem(pendingPasswordStorageKey);
      }
      window.history.replaceState({}, document.title, "/login");
      setInfo(
        pendingPassword
          ? t("login.messages.linkSignedInPasswordEnabled")
          : t("login.messages.linkSignedIn"),
      );
      await redirectIfLoggedIn();
    } catch (e) {
      fail(e);
    } finally {
      setAction(null);
    }
  }

  onMount(() => {
    void redirectIfLoggedIn(true);
    void tryCompleteEmailLinkSignIn();
  });

  const languages = [
    { value: "en", label: "English" },
    { value: "ru", label: "Русский" },
  ] as const;

  const submit: JSX.EventHandler<HTMLFormElement, SubmitEvent> = (e) => {
    e.preventDefault();
    // Empty fields are reported next to the field without a round trip to Firebase.
    if (!email().trim()) return fail({ code: "auth/missing-email" });
    if (!password()) return fail({ code: "auth/missing-password" });
    void (isRegister() ? onEmailPasswordRegister() : onEmailPasswordLogin());
  };

  const fieldError = (field: "email" | "password") => (
    <Show when={error() && (field === "email" ? errorField() === "email" : errorField() === "password" || errorField() === "both")}>
      <StartError id="auth-error">{error()}</StartError>
    </Show>
  );

  const textLink =
    "inline-flex min-h-[44px] cursor-pointer items-center px-2 text-sm font-semibold hover:underline disabled:opacity-50";

  return (
    <StartPage>
      <Illustration step="channel" still />

      <div class="space-y-2">
        <h1 class="st-heading">
          {isRegister() ? t("login.platformTitleRegister") : t("login.platformTitle")}
        </h1>
        <p class="st-lead text-[var(--st-muted)]">
          {isRegister() ? t("login.signUpSubtitle") : t("login.signInSubtitle")}
        </p>
      </div>

      <Show when={info()}>
        <div role="status" class="st-notice text-center text-sm leading-6">
          {info()}
        </div>
      </Show>

      {/* Errors that are not about one field (Google popup, network, profile) stay above the form. */}
      <Show when={error() && !errorField()}>
        <StartError id="auth-error">{error()}</StartError>
      </Show>

      <form class="space-y-4" onSubmit={submit} aria-busy={busy()} novalidate>
        <div class="space-y-2">
          <label class="st-label" for="email">
            {t("login.emailLabel")}
          </label>
          <StartInput
            ref={emailInput}
            id="email"
            type="email"
            placeholder={t("login.emailPlaceholder")}
            value={email()}
            onInput={(e) => {
              setEmail(e.currentTarget.value);
              if (fieldInvalid("email")) clearMessages();
            }}
            autocomplete="email"
            aria-invalid={fieldInvalid("email") ? "true" : undefined}
            aria-describedby={fieldInvalid("email") ? "auth-error" : undefined}
          />
          {fieldError("email")}
        </div>

        <div class="space-y-2">
          <label class="st-label" for="password">
            {t("login.passwordLabel")}
          </label>
          <div class="relative">
            <StartInput
              ref={passwordInput}
              id="password"
              type={showPassword() ? "text" : "password"}
              class="pr-14"
              placeholder={t("login.passwordPlaceholder")}
              value={password()}
              onInput={(e) => {
                setPassword(e.currentTarget.value);
                if (fieldInvalid("password")) clearMessages();
              }}
              autocomplete={isRegister() ? "new-password" : "current-password"}
              aria-invalid={fieldInvalid("password") ? "true" : undefined}
              aria-describedby={fieldInvalid("password") ? "auth-error" : undefined}
            />
            <button
              type="button"
              onClick={() => setShowPassword((v) => !v)}
              class="st-icon-btn absolute right-3 top-1/2 -translate-y-1/2"
              aria-label={t("login.showPassword")}
              aria-pressed={showPassword()}
            >
              <Icon name={showPassword() ? "visibility_off" : "visibility"} class="text-lg" />
            </button>
          </div>
          {fieldError("password")}
          <Show when={!isRegister()}>
            <div class="flex justify-end">
              <button
                type="button"
                class={`${textLink} -mr-2 text-[var(--st-red)]`}
                disabled={busy()}
                onClick={onPasswordReset}
              >
                {t("login.forgotPassword")}
              </button>
            </div>
          </Show>
        </div>

        <div class="flex flex-col items-center gap-1 pt-1">
          <StartButton
            type="submit"
            class="w-full gap-3 sm:w-auto"
            disabled={busy()}
            aria-busy={action() === "submit"}
          >
            <Show
              when={action() === "submit"}
              fallback={isRegister() ? t("login.createAccount") : t("login.signInPassword")}
            >
              <span class="st-spinner" aria-hidden="true" />
              {isRegister() ? t("login.creatingAccount") : t("login.signingIn")}
            </Show>
          </StartButton>
          <Show when={!isRegister()}>
            <button
              type="button"
              class={`${textLink} gap-2 text-[var(--st-muted)] hover:text-[var(--st-red)]`}
              disabled={busy()}
              onClick={onSendEmailLink}
            >
              <Show when={action() === "link"} fallback={t("login.sendLink")}>
                <span class="st-spinner" aria-hidden="true" />
                {t("login.sendingLink")}
              </Show>
            </button>
          </Show>
        </div>

        {/* Screen readers hear the in-flight state; the button label alone is not announced. */}
        <p class="sr-only" aria-live="polite">
          {action() === "submit"
            ? isRegister()
              ? t("login.creatingAccount")
              : t("login.signingIn")
            : action() === "link"
              ? t("login.sendingLink")
              : ""}
        </p>
      </form>

      <div class="flex items-center gap-3 text-xs uppercase tracking-[0.1em] text-[var(--st-muted)]">
        <span class="h-px flex-1 bg-[var(--st-line)]" />
        {t("login.or")}
        <span class="h-px flex-1 bg-[var(--st-line)]" />
      </div>

      <div class={telegram ? "grid grid-cols-1 gap-3 sm:grid-cols-2" : "grid grid-cols-1 gap-3"}>
        <button type="button" class="st-option gap-2" disabled={busy()} onClick={onGoogleLogin}>
          <svg aria-hidden="true" viewBox="0 0 24 24" class="size-4 shrink-0">
            <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
            <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
            <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" fill="#FBBC05" />
            <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335" />
          </svg>
          {t("login.continueGoogle")}
        </button>
        <Show when={telegram}>
          <button
            type="button"
            class="st-option"
            disabled={busy()}
            onClick={() => {
              clearMessages();
              setInfo(`${t("login.telegramTitle")}: ${t("login.telegramSoon")}`);
            }}
          >
            {t("login.methodTelegram")}
          </button>
        </Show>
      </div>

      <p class="text-center">
        <a href={isRegister() ? "/login" : "/register"} class={`${textLink} text-[var(--st-red)]`}>
          {isRegister() ? t("login.switchToSignIn") : t("login.switchToSignUp")}
        </a>
      </p>

      <div
        class="flex justify-center gap-2 border-t border-[var(--st-line)] pt-4"
        role="group"
        aria-label={t("common.language")}
      >
        <For each={languages}>
          {(language) => (
            <StartButton
              variant="small"
              aria-pressed={locale() === language.value}
              onClick={() => setLocale(language.value)}
            >
              {language.label}
            </StartButton>
          )}
        </For>
      </div>
    </StartPage>
  );
}
