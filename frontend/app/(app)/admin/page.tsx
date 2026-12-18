import type { Metadata } from "next";

import { Accounts } from "./accounts";
import { AdminContent } from "./admin-content";

export const metadata: Metadata = { title: "Accounts" };

export default function AdminPage() {
  return (
    <AdminContent title="Accounts">
      <Accounts />
    </AdminContent>
  );
}
