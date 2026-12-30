"use client";

import AdminAuthProvider from "@/components/admin/AdminAuthProvider";
import AdminSidebar, { AdminPhoneMenu } from "@/components/admin/AdminSidebar";
import AdminErrorBoundary from "@/components/admin/AdminErrorBoundary";

export default function AdminLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <AdminAuthProvider>
      <div className="flex min-h-[calc(100vh-64px)]">
        <AdminSidebar />
        <div className="flex-1 min-w-0 px-4 md:px-6 py-4">
          <AdminPhoneMenu />
          <AdminErrorBoundary>
            {children}
          </AdminErrorBoundary>
        </div>
      </div>
    </AdminAuthProvider>
  );
}
