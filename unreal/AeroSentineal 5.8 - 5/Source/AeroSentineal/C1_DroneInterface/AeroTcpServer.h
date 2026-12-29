
#pragma once

#include "CoreMinimal.h"
#include "HAL/Runnable.h"
#include "HAL/RunnableThread.h"
#include "HAL/CriticalSection.h"
#include "Sockets.h"
#include "SocketSubsystem.h"

class FSocket;

class FAeroTcpServer : public FRunnable
{
public:
    FAeroTcpServer();
    virtual ~FAeroTcpServer();

    bool StartServer(int32 Port);
    void StopServer();

    virtual uint32 Run() override;
    virtual void Stop() override;

    // Retrieves incoming requests safely.
    bool GetNextRequest(FString& OutRequest);

    // Queues a response for the TCP worker to send.
    void QueueResponse(const FString& Response);

private:
    void HandleClientConnection();
    void SendPendingResponses();

    FSocket* ListenSocket = nullptr;
    FSocket* ClientSocket = nullptr;

    int32 ServerPort = 5555;

    FThreadSafeBool bIsRunning = false;

    FRunnableThread* WorkerThread = nullptr;

    // Incoming TCP data.
    TArray<uint8> ReceiveBuffer;

    // Thread-safe request and response queues.
    FCriticalSection RequestQueueMutex;
    TArray<FString> PendingRequests;

    FCriticalSection ResponseQueueMutex;
    TArray<FString> PendingResponses;
};
