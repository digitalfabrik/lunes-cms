/*
 * Filter bar of the cmsv2 change lists: every change applies immediately.
 *
 * The value of each filter select is the URL of the filtered list, so picking
 * an option loads that URL. Typing in the search field submits the search
 * after a short pause. After the reload the focus returns to the control the
 * change came from, so keyboard users can keep going where they were.
 *
 * Anything typed into the search field while the page reloads is carried over
 * to the new page and searched for in turn, so no keystroke gets lost.
 */

const FILTER_BAR_REFOCUS_KEY = "filterBarRefocus"
const FILTER_BAR_SEARCH_DELAY_MS = 500

type FilterBarFocus = {
    id: string
    path: string
    caret: number | null
    value: string | null
}

const rememberFilterBarFocus = (
    id: string,
    caret: number | null = null,
    value: string | null = null,
): void => {
    const focus: FilterBarFocus = { id, path: window.location.pathname, caret, value }
    try {
        window.sessionStorage.setItem(FILTER_BAR_REFOCUS_KEY, JSON.stringify(focus))
    } catch {
        // Without session storage the focus is simply not restored.
    }
}

const restoreFilterBarFocus = (): void => {
    let stored: string | null = null
    try {
        stored = window.sessionStorage.getItem(FILTER_BAR_REFOCUS_KEY)
        window.sessionStorage.removeItem(FILTER_BAR_REFOCUS_KEY)
    } catch {
        return
    }
    if (!stored) {
        return
    }
    let focus: FilterBarFocus
    try {
        focus = JSON.parse(stored) as FilterBarFocus
    } catch {
        return
    }
    if (focus.path !== window.location.pathname) {
        return
    }
    const element = document.getElementById(focus.id)
    if (!element) {
        return
    }
    element.focus()
    if (!(element instanceof HTMLInputElement)) {
        return
    }
    const typedDuringReload = typeof focus.value === "string" && focus.value !== element.value
    if (typedDuringReload) {
        element.value = focus.value as string
    }
    if (typeof focus.caret === "number") {
        const caret = Math.min(focus.caret, element.value.length)
        element.setSelectionRange(caret, caret)
    }
    if (typedDuringReload) {
        // Search for what was typed while the page was loading.
        element.dispatchEvent(new Event("input"))
    }
}

const initFilterBarSelects = (): void => {
    document.querySelectorAll<HTMLSelectElement>("[data-filter-bar-select]").forEach((select) => {
        select.addEventListener("change", () => {
            rememberFilterBarFocus(select.id)
            window.location.assign(select.value)
        })
    })
}

const initFilterBarSearch = (): void => {
    const input = document.querySelector<HTMLInputElement>("[data-filter-bar-search]")
    const form = input?.form
    if (!input || !form) {
        return
    }
    const initialValue = input.value.trim()
    let timer: number | undefined
    let submitted = false

    const rememberInput = (): void =>
        rememberFilterBarFocus(input.id, input.selectionStart, input.value)

    const scheduleSearch = (): void => {
        window.clearTimeout(timer)
        timer = window.setTimeout(() => {
            if (input.value.trim() === initialValue) {
                return
            }
            submitted = true
            rememberInput()
            form.submit()
        }, FILTER_BAR_SEARCH_DELAY_MS)
    }

    input.addEventListener("input", (event) => {
        if (submitted) {
            // The page is already reloading: keep what is typed for the new page.
            rememberInput()
            return
        }
        // Wait until a word typed with an input method is complete.
        if (event instanceof InputEvent && event.isComposing) {
            return
        }
        scheduleSearch()
    })
    input.addEventListener("compositionend", () => {
        if (submitted) {
            rememberInput()
        } else {
            scheduleSearch()
        }
    })
    form.addEventListener("submit", () => {
        window.clearTimeout(timer)
        submitted = true
        rememberInput()
    })
}

const initFilterBarToggle = (): void => {
    const button = document.querySelector<HTMLButtonElement>("[data-filter-bar-toggle]")
    const panelId = button?.getAttribute("aria-controls")
    const panel = panelId ? document.getElementById(panelId) : null
    if (!button || !panel) {
        return
    }
    button.addEventListener("click", () => {
        const open = button.getAttribute("aria-expanded") === "true"
        button.setAttribute("aria-expanded", String(!open))
        panel.hidden = open
    })
}

document.addEventListener("DOMContentLoaded", () => {
    initFilterBarSelects()
    initFilterBarSearch()
    initFilterBarToggle()
    restoreFilterBarFocus()
})
