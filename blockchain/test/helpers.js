/** Minimal revert-assertion helper (avoids an extra dependency). */
async function expectRevert(promise, expectedMessage) {
  try {
    await promise;
  } catch (error) {
    const message = error.message || String(error);
    if (expectedMessage && !message.includes(expectedMessage)) {
      throw new Error(
        `Expected revert containing "${expectedMessage}" but got: ${message}`
      );
    }
    return error;
  }
  throw new Error(
    `Expected the transaction to revert${
      expectedMessage ? ` with "${expectedMessage}"` : ""
    }, but it succeeded.`
  );
}

module.exports = { expectRevert };
