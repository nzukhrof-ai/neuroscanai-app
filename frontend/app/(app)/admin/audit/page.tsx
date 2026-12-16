import type { Metadata } from "next";
import { Suspense } from "react";

import { AdminContent } from "../admin-content";
import { AuditLog } from "./audit-log";

export const metadata: Metadata = { title: "Audit log" };

export default function AuditLogPage() {
  return (
    <AdminContent title="Audit log">
      <Suspense>
        <AuditLog />
      </Suspense>
    </AdminContent>
  );
}
