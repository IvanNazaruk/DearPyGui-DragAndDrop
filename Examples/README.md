# Examples

Several scenarios, from simple to advanced.
Below you can see what they look like and a short description of each.

## [Example №1: the simplest use case](example1.py)

The simplest and most common use: drop a file on the window and the `drop` function shows its path.
![example_1](https://user-images.githubusercontent.com/46572469/210179706-f187b70b-6649-44d4-880b-a6b35a961d08.gif)

## [Example №2: little interactivity](example2.py)

An example with a little interactivity, in the form of a pop-up window that says `Drop!`
(This is "similar" to the popup in Discord when you try to send a file by drag and drop).
`drag_enter` shows the popup, `drag_leave` and `drop` hide it again.
![example_2](https://user-images.githubusercontent.com/46572469/210180323-1ab73614-0f35-49e8-b5e1-7c65c332e44b.gif)

## [Example №3: more interactivity!](example3.py)

In this example, you can only drop a file in the popup window.
Added a function `drag_over` which checks the pointing to the window and, depending on the result,
changes the theme of the window and the cursor: `COPY` over the popup, `NONE` ("not allowed") elsewhere.
![example_3](https://user-images.githubusercontent.com/46572469/210180650-b91c77d8-19da-4452-ad69-f8caa0201c32.gif)

## [Example №4: keys usage](example4.py)

Let's expand our example again, now the window theme depends on the key presses (CTRL, ALT, SHIFT).
![example_4](https://user-images.githubusercontent.com/46572469/210181492-3a9bca4a-005a-4e5c-b8cf-4a39b041ef27.gif)

## [Example №5: inheriting *DragAndDrop* or how to add an extra function to Drag And Drop](example5.py)

`set_drop` holds only one function. For several handlers, subclass `DragAndDrop`: every object
of the subclass receives the events in its methods `DragEnter`, `DragOver`, `DragLeave` and `Drop`
(the same as `set_drag_enter`, `set_drag_over`, `set_drag_leave` and `set_drop`).
An object starts receiving events when it is created (if you write your own `__init__`, call `super().__init__()`);
`.unsubscribe()` stops it and `.subscribe()` starts it again.

Functions set with `set_*` are always called first, then the `DragAndDrop` objects in the order
they were created (re-subscribed objects last). If several of them call `set_drop_effect()`,
the last call wins.

The example has five drop areas; the area you drop on shows what was dropped.

![example_5](https://user-images.githubusercontent.com/46572469/210182508-d2232d43-0df3-4531-a34b-e773f9000ef9.gif)

## [Example №6: format inspector](example6.py)

Drop anything on the window (a file, an image or a link from a browser, text from Word, a file from a zip)
and it lists every data format the source offers, with sizes and the first bytes,
plus `files`, `text`, `url`, `html` and `virtual_files` from `get_drop_data()`.
The report is also printed to the console and can be copied with the button.
