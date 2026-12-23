"use client";

import { createContext, useContext } from "react";

/**
 * #14703: can the rows below still be open?
 *
 * While a game is on, the server sends its related markets only if they are
 * open, so a quote at 0 or 1 is a bound. Once the game is finished it sends the
 * resolved and closed ones too, and a row does not say which it is. Then an
 * exact 0 or 1 may be the result, and calling a winner ">99%" would be wrong.
 */
export const OpenRowsContext = createContext(true);

export const useOpenRows = (): boolean => useContext(OpenRowsContext);
