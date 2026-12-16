"use strict";

const signup = document.getElementById("signup");
const emailForm = document.getElementById("email-form");
const codeForm = document.getElementById("code-form");
const accountForm = document.getElementById("account-form");
const success = document.getElementById("success");
const title = document.getElementById("form-title");
const step = document.getElementById("step-label");
const feedback = document.getElementById("feedback");
const email = document.getElementById("email");
const code = document.getElementById("code");
const firstTitle = title.textContent;
const firstStep = step.textContent;
let challengeId = "";
let verificationToken = "";
let verifiedEmail = "";

function showScreen(screen) {
    for (const section of [emailForm, codeForm, accountForm, success]) {
        section.hidden = section !== screen;
    }
    title.textContent = screen.dataset.title || firstTitle;
    step.textContent = screen.dataset.step || firstStep;
    step.hidden = screen === success;
    feedback.textContent = "";
    title.focus();
}

function startAgain() {
    challengeId = "";
    verificationToken = "";
    verifiedEmail = "";
    codeForm.reset();
    accountForm.reset();
    showScreen(emailForm);
    email.focus();
}

document.getElementById("restart").addEventListener("click", startAgain);
document.getElementById("restart-account").addEventListener("click", startAgain);

async function post(url, payload) {
    return fetch(url, {
        method: "POST",
        mode: "same-origin",
        cache: "no-store",
        headers: {"Content-Type": "application/json", "lang": document.documentElement.lang},
        body: JSON.stringify(payload)
    });
}

function submit(form, handler, fallbackMessage = signup.dataset.error) {
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (form.getAttribute("aria-busy") === "true") return;
        form.setAttribute("aria-busy", "true");
        for (const field of form.elements) field.disabled = true;
        feedback.className = "";
        feedback.textContent = signup.dataset.pending;
        try {
            await handler();
        } catch (error) {
            feedback.className = "error";
            feedback.textContent = error instanceof FormError ? error.message : fallbackMessage;
        } finally {
            form.removeAttribute("aria-busy");
            for (const field of form.elements) field.disabled = false;
        }
    });
}

class FormError extends Error {}

function checkRequestStatus(response) {
    if (response.status === 429) throw new FormError(signup.dataset.limit);
    if (response.status === 409) throw new FormError(signup.dataset.inProgress);
}

submit(emailForm, async () => {
    const address = email.value.trim();
    const response = await post(signup.dataset.verify, {email: address});
    checkRequestStatus(response);
    if (!response.ok) throw new FormError(signup.dataset.error);
    const result = await response.json();
    if (result.valid === false && typeof result.reason === "string") {
        throw new FormError(result.reason);
    }
    if (!result.valid || !result.challengeId) throw new FormError(signup.dataset.error);
    challengeId = result.challengeId;
    verifiedEmail = address;
    document.getElementById("sent-address").textContent = address;
    showScreen(codeForm);
});

submit(codeForm, async () => {
    const response = await post(signup.dataset.confirm, {challengeId, code: code.value});
    checkRequestStatus(response);
    if ([400, 401, 403, 410, 422].includes(response.status)) {
        throw new FormError(signup.dataset.codeError);
    }
    if (!response.ok) throw new FormError(signup.dataset.error);
    const result = await response.json();
    if (!result.verificationToken) throw new FormError(signup.dataset.error);
    verificationToken = result.verificationToken;
    challengeId = "";
    codeForm.reset();
    document.getElementById("verified-address").textContent = verifiedEmail;
    showScreen(accountForm);
});

submit(accountForm, async () => {
    const response = await post(signup.dataset.create, {
        firstName: document.getElementById("first").value.trim(),
        lastName: document.getElementById("last").value.trim(),
        email: verifiedEmail,
        verificationToken
    });
    checkRequestStatus(response);
    if (response.status === 401 || response.status === 403 || response.status === 410) {
        startAgain();
        throw new FormError(signup.dataset.proofError);
    }
    if (response.status !== 204) {
        if (response.status === 400) {
            const problem = await response.json();
            if (typeof problem.message === "string") throw new FormError(problem.message);
        }
        throw new FormError(signup.dataset.accountError);
    }
    verificationToken = "";
    verifiedEmail = "";
    accountForm.reset();
    showScreen(success);
}, signup.dataset.accountError);
