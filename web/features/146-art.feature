Feature: The art is authored in files and compiled into one atlas (design note 146 §8)
  Every sprite is a text file under web/art: one character per pixel, colours from one palette
  file. The compiler turns the sources into one atlas image and its metadata. A source it cannot
  compile fails the build, and the error names the file and the line.

  Scenario: B146.6 a row of the wrong width fails the build
    Given a sprite source whose frame holds a row one pixel too short
    When the art is compiled
    Then the build fails
    And the error names the file and the line of that row

  Scenario: B146.6 an unknown palette key fails the build
    Given a sprite source whose frame holds a character the palette does not define
    When the art is compiled
    Then the build fails
    And the error names the file, the line and the character

  Scenario: B146.6 a missing frame fails the build
    Given a sprite source that declares no frame
    When the art is compiled
    Then the build fails
    And the error names the file and the line of the sprite
    Given a sprite source whose frame ends before its last row
    When the art is compiled
    Then the build fails
    And the error names the file and the line where the frame stops

  Scenario: B146.6 a variant or a recolour that names what does not exist fails the build
    Given a variant that swaps to a key the palette does not define
    When the art is compiled
    Then the build fails
    And the error names the file and the line of the variant
    Given a recolour that names a sprite no source declares
    When the art is compiled
    Then the build fails
    And the error names the recolour file and the sprite

  Scenario: B146.6 two sources that declare the same sprite fail the build
    Given two sprite sources with the same sprite name
    When the art is compiled
    Then the build fails
    And the error names both files

  Scenario: The sources compile into one atlas
    Given the sprite sources, the palette and the recolours under web/art
    When the art is compiled
    Then every frame of every sprite, and of each of its variants, has its own place in the atlas
    And no two places overlap
    And each pixel in a place is the palette's colour for the source's character, after the sprite's recolour and the variant's swaps
    And a "." in the source is transparent
    And the same sources give the same atlas, byte for byte

  Scenario: The atlas holds what the map draws
    Given the art under web/art
    When it is compiled
    Then it holds the case file, the in-tray, the lab's rack, workbench and pegboard
    And one prop for each of the twelve business functions, all of one size and one origin
    And the floors, the wall, the desks, the chairs, the plants and the two staff bodies of the starting set

  Scenario: The starting set carries its notices
    Given the sprites copied from Oddboro under web/art/oddboro
    Then each is unchanged from its source at the recorded commit
    And the licence and the notice of their source lie beside them
    And THIRD_PARTY_NOTICES lists them
