import type { Role } from "../../frontend/lib/types";

/** There is no login here: every visitor is a reviewer of their own copy. */
export const useAuth = () => ({ hasRole: (...roles: Role[]) => roles.includes("reviewer") });
