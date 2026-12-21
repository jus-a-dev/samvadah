import type { Metadata } from "next";
import { Page } from "@/components/site-header";
import { Prepare } from "@/features/setup/prepare";

export const metadata: Metadata = { title: "Get ready" };

export default async function PreparePage({ params }: PageProps<"/interview/[id]/prepare">) {
  const { id } = await params;
  return (
    <Page narrow>
      <Prepare id={id} />
    </Page>
  );
}
