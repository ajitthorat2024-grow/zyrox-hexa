/** The only way the dashboard talks to the server: a client typed from the OpenAPI schema. */

import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    detail: string,
    readonly unmatched: string[] = [],
  ) {
    super(detail);
    this.name = "ApiError";
  }
}

const csrf: Middleware = {
  onRequest({ request }) {
    if (request.method === "GET") return request;
    const token = document.cookie.match(/(?:^|; )csrf_token=([^;]*)/)?.[1];
    if (token) request.headers.set("X-CSRF-Token", decodeURIComponent(token));
    return request;
  },
};

export const api = createClient<paths>({
  baseUrl: typeof window === "undefined" ? "" : window.location.origin,
  credentials: "include",
});
api.use(csrf);

interface Result<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** Plain wording for the problems a person can run into (the API detail is for developers). */
const FRIENDLY: Record<string, string> = {
  last_admin: "There must always be one admin.",
  email_taken: "That address cannot be invited.",
};

/** Turn an openapi-fetch result into data, or throw the server's problem details. */
export async function unwrap<T>(request: Promise<Result<T>>): Promise<T> {
  const { data, error, response } = await request;
  if (response.ok) return data as T;
  const problem = (error ?? {}) as Partial<Schemas["Problem"]>;
  throw new ApiError(
    response.status,
    problem.code ?? "unknown",
    FRIENDLY[problem.code ?? ""] ?? problem.detail ?? "Something went wrong. Please try again.",
    problem.unmatched ?? [],
  );
}
