/** What a title looks like on the screen: runs of spaces are drawn as one, and the same
 * letter can be typed as one character or as two (é, й). */
const seen = (title: string) => title.normalize("NFC").replace(/\s+/g, " ").trim();

/** `typed` names the board: deleting one asks for its title. Case counts. */
export const isTitle = (typed: string, title: string) => seen(typed) === seen(title);
