// Next's built-in 404 page follows the system's colour scheme, not the theme chosen here.
export default function NotFound() {
  return (
    <main className="gutter mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-2 py-10">
      <h1 className="text-2xl font-semibold tracking-tight">404</h1>
      <p className="text-sm text-muted">This page could not be found.</p>
    </main>
  );
}
