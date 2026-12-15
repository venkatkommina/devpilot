import { signInUrl } from "@/lib/api";

// the reasons the API gives when it sends a failed sign-in back here
const FAILURES: Record<string, string> = {
  expired: "That sign-in took too long or was replaced by another one. Try again.",
  not_allowed: "That GitHub account isn't allowed to use this demo.",
  github_error: "GitHub didn't complete the sign-in. Try again.",
};

export function SignIn({ next, failure }: { next: string; failure: string | null }) {
  return (
    <main className="gutter mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-4 py-10">
      <h1 className="text-2xl font-semibold tracking-tight">DevPilot</h1>
      <p className="text-sm text-muted">
        Sign in with your GitHub account to ask questions about a public repository. DevPilot only
        reads who you are: it asks for no access to your repositories.
      </p>
      {failure && (
        <p role="alert" className="text-sm text-bad">
          {FAILURES[failure] ?? "The sign-in didn't work. Try again."}
        </p>
      )}
      <a
        href={signInUrl(next)}
        className="btn btn-primary"
      >
        Sign in with GitHub
      </a>
    </main>
  );
}
