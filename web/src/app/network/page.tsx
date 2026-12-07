import { redirect } from "next/navigation";

/** Legacy Network route — merged into Jobs (People / Network artifact). */
export default async function NetworkRedirect({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const job = typeof sp.job === "string" ? sp.job : undefined;
  redirect(job ? `/jobs?job=${encodeURIComponent(job)}&view=people` : "/jobs?view=people");
}
