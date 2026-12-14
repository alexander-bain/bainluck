export default function GameLoading({ message = "Loading the game…" }: { message?: string }) {
  return (
    <div className="min-h-[85vh] px-4 py-8">
      <div className="mx-auto max-w-md space-y-2 rounded-3xl border-2 border-surface-border bg-surface-card p-5 text-center">
        <h1 className="text-2xl font-black text-text-primary">Oddly Fun</h1>
        <p role="status" className="text-sm text-text-secondary">{message}</p>
      </div>
    </div>
  );
}
