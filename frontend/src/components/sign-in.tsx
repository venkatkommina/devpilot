import { signInUrl } from "@/lib/api";

// the reasons the API gives when it sends a failed sign-in back here
const FAILURES: Record<string, string> = {
  expired: "That sign-in took too long or was replaced by another one. Try again.",
  not_allowed: "That GitHub account isn't allowed to use this demo.",
  github_error: "GitHub didn't complete the sign-in. Try again.",
};

export function SignIn({ next, failure }: { next: string; failure: string | null }) {
  return (
    <main className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-4 p-6">
      <h1 className="text-2xl font-semibold tracking-tight">DevPilot</h1>
      <p className="text-sm text-gray-600">
        This demo is private. Sign in with an allowed GitHub account to continue. DevPilot only
        reads who you are: it asks for no access to your repositories.
      </p>
      {failure && (
        <p role="alert" className="text-sm text-red-700">
          {FAILURES[failure] ?? "The sign-in didn't work. Try again."}
        </p>
      )}
      <a
        href={signInUrl(next)}
        className="rounded bg-gray-900 px-3 py-2 text-center text-sm font-medium text-white"
      >
        Sign in with GitHub
      </a>
    </main>
  );
}
