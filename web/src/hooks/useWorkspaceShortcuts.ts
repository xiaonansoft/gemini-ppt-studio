import { useEffect } from "react";

/** Keyboard shortcuts for SlideStudioModal: ArrowLeft/ArrowRight, Space (hold compare), Cmd/Ctrl+Z (rollback). */
export function useWorkspaceShortcuts(handlers: {
  onPrevPage: () => void;
  onNextPage: () => void;
  onUndo?: () => void;
  onHoldCompare?: (holding: boolean) => void;
}) {
  useEffect(() => {
    const isTyping = (target: EventTarget | null) =>
      target instanceof HTMLElement &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable);
    const isInteractiveControl = (target: EventTarget | null) =>
      target instanceof HTMLElement &&
      (target.tagName === "BUTTON" || target.tagName === "SELECT" || target.tagName === "A");

    const onKeyDown = (e: KeyboardEvent) => {
      if (isTyping(e.target)) return;
      if (e.key === "ArrowLeft" && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        handlers.onPrevPage();
      } else if (e.key === "ArrowRight" && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        handlers.onNextPage();
      } else if (
        e.code === "Space" &&
        !e.shiftKey &&
        !e.altKey &&
        !isInteractiveControl(e.target) &&
        handlers.onHoldCompare
      ) {
        e.preventDefault();
        handlers.onHoldCompare(true);
      } else if (
        (e.metaKey || e.ctrlKey) &&
        !e.shiftKey &&
        !e.altKey &&
        e.key.toLowerCase() === "z" &&
        handlers.onUndo
      ) {
        e.preventDefault();
        handlers.onUndo();
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === "Space" && handlers.onHoldCompare) {
        handlers.onHoldCompare(false);
      }
    };

    const onWindowBlur = () => {
      if (handlers.onHoldCompare) handlers.onHoldCompare(false);
    };

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", onWindowBlur);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", onWindowBlur);
    };
  }, [handlers]);
}
