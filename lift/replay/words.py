"""Titles, captions and measurement help for Replay. A _nobar entry replaces the bar version when appropriate.
The phrases for ends A and B in front.read and tl.read also appear in naming.WORDS."""

REPLAY = {
    'hgt': dict(
        title='Bar height over the set', title_nobar='Height over the set',
        sub='Each shaded band marks the way up. Drag along the chart to move through the set.',
        read=('Time runs left to right. Height is in centimetres from the starting position. Numbers in brackets '
              'mark partial reps. The orange line shows the current time.'),
        look='Compare the high and low points of the line and the time between them.'),
    'side': dict(
        title='Bar path from the side',
        title_nobar='Height through each rep',
        sub='The bar’s path at true scale, as if you stood beside it. Solid going up, dashed coming down.',
        sub_nobar='Height against seconds from the start of each rep. Solid going up, dashed coming down.',
        read=('The mark at the bottom right represents 10 cm. Left and right show forward and back, in either '
              'order because the stick does not record which way you faced. Speed colours run from light (slow) '
              'to dark (fast) on the way up. A ring marks a dip in speed.'),
        read_nobar=('Each line follows the stick through one rep. Speed colours run from light (slow) to dark '
                    '(fast) on the way up. A ring marks a dip in speed.'),
        look=('Overlaying reps lines up their starting heights. Small differences in path can come from '
              'uncertainty in the measurement.'),
        look_nobar='A steeper line means a faster change in height.'),
    'front': dict(
        title='Bar from the front',
        sub='The thin dotted line is level. The dot marks the stick.',
        read=('At an assumed length of 2.2 m, a tilt of 1° puts about {deg_cm} cm between the ends in height. '
              'A and B are the two ends; which one is your left is not recorded.'),
        look='Compare the ends against the dotted line. A grey dashed bar means the tilt is uncertain.'),
    'tl': dict(
        title='Tilt and roll through the rep',
        sub='The bar’s tilt and rotation during the selected rep.',
        read=('Tilt is the angle to level (+ means end A is higher). Spin is rotation about the length of the '
              'bar since the rep began. Time runs left to right in seconds.'),
        look=('Both lines use the same scale in degrees. Spin beyond the scale follows the edge of the chart. '
              'Grey dashed lines mean the readings are uncertain.')),
    'speed': dict(
        title='Speed over the set',
        sub='Above the middle line the stick is going up, below it coming down. Drag to move through the set.',
        read=('Distance from the middle line shows speed in metres per second. Shaded bands mark the upward '
              'movements. The orange line shows the current time.'),
        look='Compare peaks above the line and dips below it. A flat stretch at zero means no vertical movement.'),
    'bars': dict(
        title='Speed of each rep',
        sub='Average speed on the way up. The dashed line is your slowdown mark.',
        sub_nolimit='Average speed on the way up. No slowdown mark was set for this set.',
        read=('Each bar shows mean upward speed in metres per second. Taller is faster. An outline marks a '
              'partial rep. “Best” marks the fastest full rep. Tap a bar to pick a rep.'),
        look=('When set, the slowdown mark is a percentage below the best speed for the set or side. Orange '
              'bars fell below it. In comparison mode blue and orange identify the two selected reps.')),
    'vh': dict(
        title='Speed through the lift',
        sub='Each line is one rep’s way up, bottom on the left, top on the right. Higher is faster.',
        read=('Height is a percentage of each rep’s upward travel so different distances line up. Speed is in '
              'metres per second. The selected rep is bold. Tap a line to pick a rep.'),
        look='A ring marks a dip where speed fell and rose again. Compare where the rings fall along the way up.'),
    'panel': dict(
        title='This rep',
        sub='Pick a rep in the table or step through the set with the player.',
        read=('Duration is time in motion. The gap after each phase runs to the start of the next movement. '
              'Mean and peak are the average and highest speeds during that phase, both shown as positive values.'),
        look=('All time bars use the same scale. Travel is the distance up. An impact can leave the time known '
              'but the speed unavailable. A gap at the end of a set or across a break may be unknown.')),
}
