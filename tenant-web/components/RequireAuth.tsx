"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { useApp } from "./AppProvider";
import { isStaff } from "@/lib/session";

// UI gate only. The tenant API enforces RBAC server-side (auth_rbac.py); this just avoids showing empty screens.
export function RequireAuth({ staff = false, children }: { staff?: boolean; children: ReactNode }) {
  const { session } = useApp();
  if (!session) {
    return <p className="notice">Please <Link href="/auth/">sign in</Link> to continue.</p>;
  }
  if (staff && !isStaff(session)) {
    return <p className="notice">This area is for staff. Go to <Link href="/account/">your account</Link>.</p>;
  }
  return <>{children}</>;
}
