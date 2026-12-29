/*
 * Wires a play button to the audio element named in its aria-controls.
 * The waveform is optional: buttons without one only play the recording.
 */
const initAudioPlayer = (button: HTMLButtonElement): void => {
    const audioId = button.getAttribute("aria-controls")
    const audio = audioId ? document.getElementById(audioId) : null
    if (!(audio instanceof HTMLAudioElement)) {
        return
    }
    const waveform = button.closest(".media__audio")?.querySelector<HTMLElement>(".media__waveform")
    let frame = 0

    // fills the waveform up to the position the recording is currently at
    const renderProgress = (): void => {
        if (!waveform) {
            return
        }
        let progress = 0
        if (audio.ended) {
            // the last frame can stop just short of the duration
            progress = 100
        } else if (Number.isFinite(audio.duration) && audio.duration > 0) {
            progress = (audio.currentTime / audio.duration) * 100
        }
        waveform.style.setProperty("--audio-progress", `${progress}%`)
    }

    const trackProgress = (): void => {
        renderProgress()
        frame = requestAnimationFrame(trackProgress)
    }

    const stopTracking = (): void => {
        cancelAnimationFrame(frame)
        renderProgress()
    }

    button.addEventListener("click", function () {
        // only one recording plays at a time
        document.querySelectorAll<HTMLAudioElement>("audio").forEach(function (other) {
            if (other !== audio) {
                other.pause()
            }
        })
        audio.currentTime = 0
        void audio.play()
    })

    // dims the button for as long as the recording is running
    audio.addEventListener("play", function () {
        button.classList.add("media__play--playing")
        trackProgress()
    })
    audio.addEventListener("pause", function () {
        button.classList.remove("media__play--playing")
        stopTracking()
    })
    audio.addEventListener("ended", function () {
        button.classList.remove("media__play--playing")
        stopTracking()
    })
}

const initFeedbackDialog = (): void => {
    const dialog = document.querySelector<HTMLDialogElement>("dialog#expert-review-feedback")
    if (!dialog) {
        return
    }

    const statusInput = dialog.querySelector<HTMLInputElement>("input[name='review_status']")!
    const titleElement = dialog.querySelector<HTMLElement>("#dialog-title")!
    const subtitleElement = dialog.querySelector<HTMLElement>("#dialog-hint")!
    const submitLabelElement = dialog.querySelector<HTMLElement>("#dialog__submit-label")!
    const reasonSelect = dialog.querySelector<HTMLSelectElement>("select[name='reason']")!
    const commentField = dialog.querySelector<HTMLTextAreaElement>("textarea[name='comment']")!
    const commentCounter = dialog.querySelector<HTMLElement>("#comment-character-count")!
    const reasonStatuses = reasonSelect.dataset.statuses!.split(" ")

    const updateCommentCounter = (): void => {
        commentCounter.textContent = `${commentField.value.length}/${commentField.maxLength}`
    }
    commentField.addEventListener("input", updateCommentCounter)

    const showReasonsFor = (status: string): void => {
        reasonSelect.value = ""
        reasonSelect.querySelectorAll("optgroup").forEach(function (group, index) {
            const applies = reasonStatuses[index] === status
            group.hidden = !applies
            // a disabled group cannot be picked, even where `hidden` is ignored
            group.disabled = !applies
        })
    }

    /*
     * Opens the dialog for the decision of the given trigger button
     */
    const openDialog = (trigger: HTMLElement): void => {
        const status = trigger.getAttribute("data-review-status")!
        const label = trigger.getAttribute("data-label")!
        const subtitle = trigger.getAttribute("data-subtitle")!
        const submitText = trigger.getAttribute("data-submit")!
        statusInput.value = status
        titleElement.textContent = label
        subtitleElement.textContent = subtitle
        submitLabelElement.textContent = submitText
        commentField.value = ""
        updateCommentCounter()
        showReasonsFor(status)

        // lets the stylesheet colour the dialog for this decision
        dialog.dataset.status = status

        dialog.showModal()
    }

    document.querySelectorAll<HTMLElement>("[data-review-status]").forEach(function (trigger) {
        trigger.addEventListener("click", function () {
            openDialog(trigger)
        })
    })

    dialog.querySelectorAll<HTMLElement>("[data-dialog-close]").forEach(function (button) {
        button.addEventListener("click", () => dialog.close())
    })
}

document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll<HTMLButtonElement>("button.media__play").forEach(initAudioPlayer)
    initFeedbackDialog()
})
