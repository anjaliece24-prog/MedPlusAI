document.addEventListener("DOMContentLoaded", function () {
    console.log("Welcome to MediPlusAI!");

    const buttons = document.querySelectorAll(".primary-button, .nav-button");

    buttons.forEach(function (button) {
        button.addEventListener("click", function () {
            console.log("Welcome to your healthcare journey!");
        });
    });
});