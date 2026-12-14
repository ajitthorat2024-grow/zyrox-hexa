"use client";

import { useSyncExternalStore } from "react";

const SCENARIO_KEY = "zyrox_mock_scenario";
const subscribe = () => () => {};

/**
 * True only on the demo mock, where a few labels are test figures. The "real" scenario (and any
 * real backend) turns it off, so the page shows measured data and "Not measured yet" only.
 */
function readSample(): boolean {
  return (
    process.env.NEXT_PUBLIC_API_MOCKING === "on" && localStorage.getItem(SCENARIO_KEY) !== "real"
  );
}

export const useSampleMode = (): boolean =>
  useSyncExternalStore(subscribe, readSample, () => false);
