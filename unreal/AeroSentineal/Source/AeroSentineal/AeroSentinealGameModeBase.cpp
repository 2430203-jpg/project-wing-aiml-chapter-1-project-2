// Copyright Epic Games, Inc. All Rights Reserved.


#include "AeroSentinealGameModeBase.h"

#include "GameFramework/PlayerController.h"

AAeroSentinealGameModeBase::AAeroSentinealGameModeBase()
{
	// This is a simulation, not a shooter: the airframe is authored into the level, not spawned by
	// the player-start path. AAeroDockingStation adopts that airframe and possesses it, so letting
	// the base class deploy its own pawn leaves a stray ADefaultPawn sphere parked on the pad at the
	// same world position as the drone — which reads as the drone clipping through a ball.
	DefaultPawnClass = nullptr;

	// A controller is still needed: it is what the station possesses the airframe with, and it owns
	// the HUD and the camera manager that the chase view renders through.
	PlayerControllerClass = APlayerController::StaticClass();

	// Nothing to auto-pick-up: the station hands the airframe over explicitly once it has adopted it.
	bStartPlayersAsSpectators = false;
}

