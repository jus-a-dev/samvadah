import Link from "next/link";
import { Page } from "@/components/site-header";
import { buttonClass } from "@/components/ui";

export default function NotFound() {
  return (
    <Page narrow>
      <h1 className="text-3xl">There&apos;s no page here</h1>
      <p className="mt-3 mb-6 text-muted">The link may be mistyped or out of date.</p>
      <Link href="/history" className={buttonClass()}>
        See your interviews
      </Link>
    </Page>
  );
}
