/**
 * Public entry point for a storage grid view. Pages use this name so the workspace behind it
 * can be reorganised without changing them.
 */

import { forwardRef } from "react";
import type { Ref } from "react";
import type { StorageViewProps, StorageViewHandle } from "./types";
import StorageWorkspace from "./StorageWorkspace";

export default forwardRef(function StorageView(
  props: StorageViewProps,
  ref: Ref<StorageViewHandle>
) {
  return <StorageWorkspace {...props} ref={ref} />;
});
