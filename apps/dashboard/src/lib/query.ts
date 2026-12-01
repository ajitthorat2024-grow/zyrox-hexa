"use client";

import {
  useMutation,
  useQueryClient,
  type InfiniteData,
  type QueryKey,
} from "@tanstack/react-query";

import { ApiError } from "@/api/client";
import { useToast } from "@/components/ui/overlays";

/** Live counts arrive over the agent WebSocket later; until then, never poll faster than this. */
export const LIVE_REFETCH_MS = 30_000;

export interface Pages<T> {
  items: T[];
  next_cursor?: string | null;
}

/**
 * A change on the server. Success shows a toast and refreshes the listed data.
 * `removes` hides a list item at once and puts it back if the server refuses.
 */
export function useAction<V = void, R = unknown>(
  run: (variables: V) => Promise<R>,
  options: {
    success?: string | ((variables: V, result: R) => string);
    refresh?: QueryKey[];
    removes?: { key: QueryKey; id: (variables: V) => string };
    onSuccess?: (result: R, variables: V) => void;
    onError?: (error: Error, variables: V) => void;
  } = {},
) {
  const client = useQueryClient();
  const toast = useToast();
  return useMutation<R, Error, V, { undo: [QueryKey, unknown][] }>({
    mutationFn: run,
    onMutate: async (variables) => {
      const { removes } = options;
      if (!removes) return { undo: [] };
      await client.cancelQueries({ queryKey: removes.key });
      const undo = client.getQueriesData({ queryKey: removes.key });
      const id = removes.id(variables);
      client.setQueriesData<InfiniteData<Pages<{ id: string }>>>(
        { queryKey: removes.key },
        (data) =>
          data?.pages
            ? {
                ...data,
                pages: data.pages.map((p) => ({ ...p, items: p.items.filter((i) => i.id !== id) })),
              }
            : data,
      );
      return { undo };
    },
    onSuccess: (result, variables) => {
      const { success } = options;
      if (success) toast(typeof success === "function" ? success(variables, result) : success);
      options.onSuccess?.(result, variables);
    },
    onError: (error, variables, context) => {
      for (const [key, data] of context?.undo ?? []) client.setQueryData(key, data);
      // The grounding failure is explained next to the draft, not in a toast.
      if (!(error instanceof ApiError && error.code === "grounding_failed")) {
        toast(error.message, "error");
      }
      options.onError?.(error, variables);
    },
    onSettled: () => {
      for (const key of options.refresh ?? []) void client.invalidateQueries({ queryKey: key });
    },
  });
}
