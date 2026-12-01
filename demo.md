# Unity game implementation

Build a single-player prototype where the player collects three pickups and reaches an exit. The exit unlocks once all three pickups are collected.

## Scene setup

1. Create a scene named `DemoLevel` with a floor, a player, three pickups, and an exit.
2. Add a `CharacterController` to the player and a `PlayerMovement` C# component to handle movement. Assign the movement input action in the Inspector.
3. Give each pickup a trigger collider and a kinematic Rigidbody. Attach a `Pickup` component that reports collection to the game state once and disables the pickup.
4. Add a `GameSession` component to track the pickup count and completion state. Assign the session to the pickups and the exit trigger.
5. Add a HUD that displays the current count and tells the player when the exit unlocks.

## Definition of done

- Entering the exit before collecting all three pickups leaves the game running.
- Each pickup increments the count once, even if the player enters its trigger twice.
- Collecting the third pickup unlocks the exit and updates the HUD.
- Entering the unlocked exit shows the completion screen once.
- Restarting the scene resets the pickups, HUD, and exit.
