import {
  Link,
  Outlet,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";
import { DisclosureModal } from "../components/DisclosureModal";
import { DiscussionPage } from "../pages/DiscussionPage";
import { HomePage } from "../pages/HomePage";

function NotFoundPage() {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-bg-primary px-4 text-center text-text-primary">
      <p className="text-sm text-text-secondary">Page not found.</p>
      <Link
        to="/"
        className="mt-4 text-sm text-text-primary underline underline-offset-4 hover:text-text-secondary"
      >
        Virtual Society
      </Link>
    </div>
  );
}

const rootRoute = createRootRoute({
  component: () => (
    <>
      <Outlet />
      <DisclosureModal />
    </>
  ),
  notFoundComponent: NotFoundPage,
});

const homeRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  component: HomePage,
});

const discussionRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/d/$discussionId",
  component: DiscussionRouteComponent,
});

function DiscussionRouteComponent() {
  const { discussionId } = discussionRoute.useParams();
  return <DiscussionPage discussionId={discussionId} />;
}

const routeTree = rootRoute.addChildren([homeRoute, discussionRoute]);

export const router = createRouter({
  routeTree,
  defaultNotFoundComponent: NotFoundPage,
});

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
