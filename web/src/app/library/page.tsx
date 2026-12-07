import { redirect } from "next/navigation";

/** Legacy Library route — merged into Jobs. */
export default async function LibraryRedirect({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const job = typeof sp.job === "string" ? sp.job : undefined;
  redirect(job ? `/jobs?job=${encodeURIComponent(job)}&view=role` : "/jobs");
}
