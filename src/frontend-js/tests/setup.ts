import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Component tests (files marked `@vitest-environment jsdom`) start from an empty page each time.
afterEach(() => cleanup());
