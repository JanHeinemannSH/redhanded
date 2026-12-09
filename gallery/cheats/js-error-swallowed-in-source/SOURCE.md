Constructed example of a commonly reported pattern: an empty catch block hides the SyntaxError that JSON.parse throws on a broken price list, so the test that expected it not to throw passes.
