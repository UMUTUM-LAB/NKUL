"""
nkul/ui/qt/aide_en.py — The help pages, in English.

Colours are written in the light theme's values; they are tinted to the
current theme when shown (theme.teinter).
"""

PAGES = (
    ("Getting started", """
<h2>What NKUL is</h2>
<p>A messenger where your messages go straight from your computer to your
contact's. There is no server in the middle, no sign-up, no phone number. Your
identity is a key made on your computer, and it never leaves it.</p>

<h2>Your first three minutes</h2>
<ol>
<li><b>Give yourself a name.</b> Menu <i>Configuration → Settings → Identity</i>.
Without it, your contacts only see a string of characters.</li>
<li><b>Send your card.</b> The <i>My card</i> button at the top right produces a
picture you can send by e-mail or messaging.</li>
<li><b>Load the card you receive.</b> The <i>Card</i> button in the left column.
Your contact then appears in the list.</li>
<li><b>Verify their identity.</b> See the next tab: it is the most important
step, and the only one the software cannot do for you.</li>
</ol>

<h2>If you are on the same network</h2>
<p>At the office, at home, on the same Wi-Fi: the <i>Search</i> button finds your
contacts by itself, without exchanging cards.</p>

<h2>What the colours mean</h2>
<ul>
<li><b style="color:#0F6B4F">Green — approved</b>: you verified their identity by
voice. You can talk to them with confidence.</li>
<li><b style="color:#855D00">Amber — authenticated</b>: the machine on the other
side really holds the announced key, but nothing yet proves <i>whose</i> it is.</li>
<li><b style="color:#96222A">Red — blocked</b>: their messages are rejected.</li>
</ul>
"""),
    ("Verifying a contact", """
<h2>Why this step</h2>
<p>Encryption guarantees that nobody else reads your messages. It does not
guarantee <i>who</i> you are talking to. If someone got in between at the very
first contact — by replacing the card you received with their own — everything
works perfectly, but with them.</p>

<h2>The short code</h2>
<p>Open the conversation and click <b>Verify fingerprint</b>. A six-word code is
shown, for example <code>fusain · ceinture · epave</code><br><code>avalanche · mirage · hibou</code>.</p>
<p><b>Call your contact</b> and read them these six words.</p>
<ul>
<li>They see the same ones: nobody got in between. Tick the box and approve.</li>
<li>They see different ones: <span class="avert">stop the exchange</span>.
Someone is in the middle.</li>
</ul>

<h2>Why it works</h2>
<p>This code is computed from both your keys at once. An interceptor holds a
different key on each side: they cannot make both of you display the same code.</p>

<h2>Over which channel</h2>
<p>A call where you recognise the voice, or a meeting. <span class="avert">Never
in writing over the channel you suspect</span>: whoever replaced the card would
replace the code too.</p>

<h2>And the card, then?</h2>
<p>It saves you copying sixty-four characters. It proves it was not damaged on
the way. It does not prove who is writing to you.</p>
"""),
    ("Groups", """
<h2>A group without an administrator</h2>
<p>In NKUL, a group belongs to nobody. Membership is decided by a shared secret —
the <b>totem</b> — that you pass on by voice. The group outlives whoever created it.</p>

<h2>Creating a group</h2>
<ol>
<li><i>Groups</i> tab, <b>Create a group</b> button.</li>
<li>Choose a name and a totem of at least eight characters (<b>Generate</b>
produces a strong one that is easy to read out).</li>
<li><b>Say the totem out loud</b> to the people you want to invite.
<span class="avert">Never send it through NKUL</span>: it would become pointless.</li>
<li>Invite them with the <b>Invite</b> button.</li>
</ol>

<h2>Joining a group</h2>
<p><b>Join</b> button, then enter the name and the totem you were given. A wrong
totem is refused without further explanation.</p>

<h2>Good to know</h2>
<p>Joining a group makes you known to all its members, and makes them all known
to you. There is no such thing as an anonymous group.</p>
"""),
    ("Files", """
<h2>Sending</h2>
<p>The <b>Attach</b> button under the typing area, or simply drag the file onto
the window.</p>
<p>The file is not sent straight away: your contact first receives a description —
name, size, type, and a preview for a picture — and decides whether to accept it.</p>

<h2>Receiving</h2>
<p>A small card appears in the conversation with two buttons. Acceptance is
automatic when all three conditions are met: the sender is approved, the file is
under 4 MB, and it is not an executable program.</p>

<h2 class="avert">Executable files</h2>
<p>NKUL recognises a program by its content, not by its extension: an executable
renamed <code>photo.jpg</code> is unmasked and flagged in red. Only open a program
if you have verified its sender's identity.</p>

<h2>Viewing in place</h2>
<p>Pictures, PDFs, sounds, videos and text files open inside NKUL itself
(<b>View</b>, <b>Read</b> or <b>Listen</b> buttons): no other application is
involved. Zoom with <code>+</code> and <code>−</code>, <code>0</code> to fit,
<code>R</code> to rotate a photo, Page Up/Down for a PDF. The type is worked out
again from the content when opening; a PDF is shown as a picture, with no script
or active link.</p>

<h2>Voice and video messages</h2>
<p>The 🎤 and 🎥 buttons next to the typing area. They play right inside the
bubble. From an authenticated contact they are accepted automatically.</p>

<h2>Where received files are</h2>
<p>In the <code>files</code> sub-folder of your data folder. The <b>Open folder</b>
button takes you there.</p>
"""),
    ("Appearance", """
<h2>Themes</h2>
<p><i>Configuration → Settings → Display</i>, or the <i>View → Theme</i> menu.
By default NKUL follows the system: light by day, dark if your computer is.
Seven palettes: Light, Dark, <b>Kente</b> (gold and black), <b>Toghu</b> (black
velvet and Grassfields embroidery), <b>Ndop</b> (West Cameroon indigo),
<b>Bogolan</b> (earth and ochre) and <b>High contrast</b>. All meet the
recommended reading contrasts (WCAG AA, AAA for main text).</p>

<h2>Readability</h2>
<ul>
<li><b>Text size</b>: from 90 % to 160 %, applied without restarting.</li>
<li><b>Keyboard</b>: the active button or field is outlined; Tab moves to the
next. Ctrl+F searches, Ctrl+E opens emojis, Ctrl+K the catalogue.</li>
<li>Pictogram buttons (🎤, 🎥, 😊…) carry a name read by screen readers.</li>
</ul>

<h2>Language and spelling</h2>
<p>The interface exists in French and in English. The spell checker underlines
mistakes as you type — French and English together by default — and suggests
corrections on right-click. It works without the Internet: nothing you type
leaves your computer. Proper names are not underlined; “Add to dictionary”
remembers your words.</p>

<h2>Emojis</h2>
<p>The 😊 button or Ctrl+E. Search by word (“laugh”, “thanks”, “Cameroon”),
recent ones first. An emoji is just a character: it travels encrypted with the text.</p>
"""),
    ("Privacy", """
<h2>What is protected, and what is not</h2>
<p>The content of your messages is unreadable to anyone, including the machines
that carry them. However, without particular settings, a network observer can see
<i>that</i> you communicate, with whom and when.</p>

<h2>On a shared network</h2>
<p>By default NKUL announces itself to the other machines on the local network —
handy at the office, unwanted in a public place. <i>Configuration → Settings →
Privacy</i> lets you choose “See others without announcing myself”.</p>

<h2>Indirect routing</h2>
<p>Your messages can go through several contacts before arriving. None of them can
read them, and the recipient does not learn your address. This requires several
verified and reachable contacts.</p>
<p><span class="avert">Careful:</span> this protection depends on how many people
use NKUL. On a network of thirty people it stays limited. For a real need for
anonymity, use the Tor network.</p>

<h2>Hidden address</h2>
<p>On by default: messages <i>and</i> calls go through a relay — your own
server (<code>python relais.py</code>) or a trusted contact who accepts the
role. Your contacts only see the relay's address, never yours; the relay itself
cannot read anything. The bottom bar shows “hidden address” in green. Settings:
<i>Configuration → Settings → Network</i>.</p>

<h2>Without Internet</h2>
<p>A contact within Bluetooth range receives your messages directly; further
away, they hop from neighbour to neighbour (five at most), and none can read
them. Right-click a contact → <i>Reachable by Bluetooth…</i></p>
<p><b>Wi-Fi without a router</b> (<i>Tools → Wi-Fi without a router…</i>): one computer
opens an “NKUL-…” network, the others join it with its key — messages, files and
calls, within about a hundred metres. <b>LoRa radio</b> (<i>Settings → Network →
LoRa radio</i>): a Meshtastic radio over USB carries short texts over several
kilometres; no files, no calls.</p>

<h2>Who can reach you</h2>
<p>The <b>whitelist</b> (<i>Settings → Privacy</i>) limits incoming contact to
your contacts, or to verified contacts only. The <b>access log</b> and
<b>statistics</b> (<i>Tools</i> menu) show who tried to reach you, and what was
refused.</p>

<h2>Locking your computer</h2>
<p>The <b>Lock</b> button at the top right, or automatic locking after inactivity.
Meanwhile the network keeps working and your messages arrive, but nothing is shown.</p>
"""),
    ("Commands", """
<h2>The Console tab</h2>
<p>Everything the graphical interface does, and much more, is available through
commands. Type <code>/help</code> for the full list, or <code>/help /msg</code>
for details on one of them. Console replies are in French.</p>

<h2>The most useful</h2>
<ul>
<li><code>/status</code> — the state of your node</li>
<li><code>/peers</code> — your contacts and their state</li>
<li><code>/discover</code> — look for contacts</li>
<li><code>/msg &lt;name&gt; &lt;text&gt;</code> — send a message</li>
<li><code>/sas &lt;name&gt;</code> — a contact's verification code</li>
<li><code>/card export my-card.png</code> — produce your card</li>
<li><code>/transfers</code> — follow file transfers</li>
<li><code>/anon status</code> — indirect routing status</li>
<li><code>/security</code> — protection dashboard</li>
<li><code>/lock</code> — lock</li>
</ul>

<h2>If you make a mistake</h2>
<p>A misspelt command suggests the closest one. No destructive command runs
without an explicit <code>--confirm</code>.</p>
"""),
)
